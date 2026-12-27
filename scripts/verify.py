"""Run from the application root with the local Compose database up."""

import shutil
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
core = root / "services/core"
web = root / "apps/web"


def run(directory: Path, command: str) -> None:
    print(f"[{directory.name}] {command}", flush=True)
    executable, *args = command.split()
    subprocess.run(
        [shutil.which(executable) or executable, *args], cwd=directory, check=True
    )


for args in ("-m unittest discover -s Twerz-Start/reference -v", "Twerz-Start/reference/case.py"):
    subprocess.run([sys.executable, "-B", *args.split()], cwd=root, check=True)

run(core, "uv sync --locked")
run(core / "ocr", "npm ci --ignore-scripts")
for command in (
    "ruff format --check .",
    "ruff check .",
    "mypy src migrations tests",
    "alembic upgrade head",
    "alembic current --check-heads",
    "pytest -q",
):
    run(core, f"uv run --locked {command}")

run(web, "npm ci")
for command in ("generate -- --check", "lint", "typecheck", "test", "build"):
    run(web, f"npm run {command}")
