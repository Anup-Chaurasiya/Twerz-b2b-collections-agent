"""Offline Compose policy and spend check. No Docker daemon or provider required."""

import argparse
import ipaddress
import json
import os
import re
import subprocess
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parent
SMTP = {"SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_SENDER"}
OPTIONAL = SMTP | {"PUBLIC_SIGNUP", "EMAIL_ENABLED", "SUPPORT_EMAIL"}
SECRET = [
    "MIGRATION_PASSWORD",
    "RUNTIME_PASSWORD",
    "IDENTITY_PASSWORD",
    "WORKER_PASSWORD",
    "CLIENT_SECRET",
    "FACTOR_KEY",
    "API_KEY",
    "API_SECRET",
    "WORKER_KEY",
    "WORKER_SECRET",
]
FIELDS = set(
    [
        "PROFILE",
        "ENVIRONMENT",
        "ORIGIN",
        "ISSUER",
        "CLIENT_ID",
        "CALLBACK",
        "BIND_IP",
        "PRIVATE_DB_IP",
        "BUCKET",
        "REGION",
        "OBJECT_ENDPOINT",
        "TLS_DIR",
        "SCAN_DIR",
        "RESULTS_TENANTS",
        "REVIEW_TENANTS",
        "BUDGET_PAISE",
        "CORE_IMAGE",
        "WEB_IMAGE",
        "SCAN_IMAGE",
    ]
    + SECRET
)


def require(ok: bool, message: str) -> None:
    if not ok:
        raise SystemExit(message)


def private_bind(value: str) -> bool:
    address = ipaddress.ip_address(value)
    return address.version == 4 and (
        address.is_loopback
        or any(
            address in ipaddress.ip_network(net)
            for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        )
    )


def check(path: Path, profile: str, live: bool) -> dict[str, str]:
    config = {}
    for line in path.read_text(encoding="utf8").splitlines():
        if not line or line.startswith("#"):
            continue
        k, sep, v = line.partition("=")
        require(
            bool(
                sep
                and k not in config
                and (v or k in ("RESULTS_TENANTS", "REVIEW_TENANTS"))
                and not re.search(r"""[\s$#'"]""", v)
            ),
            "Invalid or repeated field",
        )
        config[k] = v
    c = config
    env = "production" if profile == "pilot" else "staging"
    require(
        set(c) - OPTIONAL == FIELDS
        and c["PROFILE"] == profile
        and c["ENVIRONMENT"] == env,
        "Wrong profile or fields",
    )
    for flag in ("EMAIL_ENABLED", "PUBLIC_SIGNUP"):
        require(c.get(flag, "false") in ("true", "false"), "Invalid signup flag")
    email = c.get("EMAIL_ENABLED") == "true"
    require(set(c) & SMTP == (SMTP if email else set()), "Check SMTP configuration")
    if email:
        require(
            c["SMTP_PORT"].isdigit()
            and 0 < int(c["SMTP_PORT"]) <= 65535
            and "@" in c["SMTP_SENDER"]
            and c["SMTP_PASSWORD"] not in {c[k] for k in SECRET},
            "Check SMTP settings and separate credentials",
        )
    if live:
        require(
            bool(
                re.fullmatch(
                    r"[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com", c["CLIENT_ID"]
                )
            ),
            "Google web client ID required",
        )
    for k in ["ORIGIN", "OBJECT_ENDPOINT"]:
        require(
            bool(re.fullmatch(r"https://[a-z0-9][a-z0-9.-]+", c[k])),
            "HTTPS hostname required",
        )
    require(
        c["ISSUER"] == "https://accounts.google.com"
        and c["CALLBACK"] == c["ORIGIN"] + "/api/v1/auth/google/callback",
        "Check managed identity",
    )
    require(
        bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", c["BUCKET"]))
        and c["BUCKET"].endswith("-" + env)
        and c["BUDGET_PAISE"].isdigit()
        and int(c["BUDGET_PAISE"]) > 0,
        "Storage or budget mismatch",
    )
    require(
        any(
            ipaddress.ip_address(c["PRIVATE_DB_IP"]) in ipaddress.ip_network(net)
            for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ),
        "Require private database",
    )
    require(private_bind(c["BIND_IP"]), "Bind private ingress only")
    for k in ("CORE_IMAGE", "WEB_IMAGE", "SCAN_IMAGE"):
        require(
            bool(re.fullmatch(r"[^@]+@sha256:[0-9a-f]{64}", c[k])), "Pin image digests"
        )
    for tenant in filter(
        None, (c["RESULTS_TENANTS"] + "," + c["REVIEW_TENANTS"]).split(",")
    ):
        require(
            bool(re.fullmatch("[a-f0-9-]{36}", tenant)) and str(UUID(tenant)) == tenant,
            "Invalid tenant",
        )
    require(len({c[k] for k in SECRET}) == len(SECRET), "Separate credentials")
    if live:
        require(
            all(
                ".invalid" not in v and not v.startswith(("synthetic-", "fixture"))
                for v in c.values()
            ),
            "Template values forbidden",
        )
    for role in ("api", "worker"):
        policy = json.loads(
            (ROOT / f"{role}.policy.json").read_text().replace("${BUCKET}", c["BUCKET"])
        )
        for row in policy["Statement"]:
            require(
                row["Resource"]
                in {
                    f"arn:aws:s3:::{c['BUCKET']}/*/{kind}/*"
                    for kind in ("proofs", "exports")
                }
                and set(row["Action"])
                <= {"s3:GetObject", "s3:PutObject", "s3:DeleteObject"},
                "Unsafe object grant",
            )
    require(
        not (FIELDS | OPTIONAL).intersection(os.environ),
        "Unset conflicting shell overrides",
    )
    subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            str(path.resolve()),
            "-f",
            str(ROOT / "release.yaml"),
            "--profile",
            "*",
            "config",
            "--quiet",
        ],
        check=True,
    )
    return c


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--staging", type=Path)
    parser.add_argument("--pilot", type=Path)
    parser.add_argument("--spent-paise", type=int)
    args = parser.parse_args()
    a, b = [
        check(path or ROOT / (profile + ".example"), profile, bool(path))
        for profile, path in (("staging", args.staging), ("pilot", args.pilot))
    ]
    for k in ("ORIGIN", "CLIENT_ID", "CALLBACK", "BUCKET", "PRIVATE_DB_IP", "TLS_DIR"):
        require(a[k] != b[k], "Shared " + k)
    require(
        not {a[k] for k in [*SECRET, "SMTP_PASSWORD"] if k in a}.intersection(
            b[k] for k in [*SECRET, "SMTP_PASSWORD"] if k in b
        ),
        "Credentials shared across environments",
    )
    print("Both profiles valid")
    if args.spent_paise is not None:
        cap = min(int(c["BUDGET_PAISE"]) for c in (a, b))
        require(args.spent_paise >= 0, "Invalid spend")
        percent = args.spent_paise * 100 // cap
        level = "stop" if percent >= 100 else "warn" if percent >= 80 else "ok"
        print(
            json.dumps({"event": "hosting_budget", "percent": percent, "level": level})
        )
        raise SystemExit({"stop": 2, "warn": 1, "ok": 0}[level])


if __name__ == "__main__":
    main()
