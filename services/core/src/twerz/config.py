import re
from typing import Literal, Self

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TWERZ_",
        env_file="../../.env",
        hide_input_in_errors=True,
        extra="ignore",
    )
    env: Literal["local", "test", "production", "staging"]
    db_name: str = Field(
        default="twerz_local",
        pattern=r"^(twerz_local|twerz_staging|twerz_production|twerz_test_[0-9a-f]{32})$",
    )
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=55432, ge=1, le=65535)
    integrations: bool = False

    @model_validator(mode="after")
    def no_integrations(self) -> Self:
        if self.db_host not in ("127.0.0.1", "db") and not (
            self.env == "production"
            and self.db_port == 5432
            and len(self.db_host) <= 253
            and re.fullmatch(
                r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
                self.db_host,
            )
            and not self.db_host.split(".")[0].endswith("-pooler")
        ):
            raise ValueError("Use a direct production database hostname")
        if self.env in ("local", "test") and self.db_name in (
            "twerz_staging",
            "twerz_production",
        ):
            raise ValueError("Local environment only")
        if self.integrations:
            raise ValueError("Integrations disabled")
        return self


class MigrationSettings(DatabaseSettings):
    db_password: SecretStr = Field(min_length=1)

    @model_validator(mode="after")
    def validate_migration(self) -> Self:
        password = self.db_password.get_secret_value()
        if not password.strip() or (
            self.env in ("staging", "production")
            and (
                password.startswith("synthetic-") or self.db_name != "twerz_" + self.env
            )
        ):
            raise ValueError("Migration credentials required")
        return self


class OperatorSettings(DatabaseSettings):
    operator_role: Literal["twerz_inviter", "twerz_recovery"]
    operator_password: SecretStr = Field(min_length=1)

    @model_validator(mode="after")
    def validate_operator(self) -> Self:
        password = self.operator_password.get_secret_value()
        if not password.strip() or (
            self.env in ("staging", "production")
            and (
                self.db_name != "twerz_" + self.env or password.startswith("synthetic-")
            )
        ):
            raise ValueError("Dedicated operator credentials required")
        return self


class WorkerSettings(DatabaseSettings):
    worker_password: SecretStr = SecretStr("synthetic-worker-only")

    @model_validator(mode="after")
    def validate_worker(self) -> Self:
        password = self.worker_password.get_secret_value()
        if not password.strip() or (
            self.env not in ("local", "test")
            and (
                password.startswith("synthetic-") or self.db_name != "twerz_" + self.env
            )
        ):
            raise ValueError("Worker credentials required")
        return self


class Settings(DatabaseSettings):
    runtime_password: SecretStr = SecretStr("synthetic-runtime-only")
    identity_password: SecretStr = SecretStr("synthetic-identity-only")
    local_identity: bool = False
    daily_xml: bool = False
    origin: str = "http://localhost:5173"
    issuer: str = ""
    public_signup: bool = False
    email_enabled: bool = False
    migration_enabled: bool = False
    legacy_proof: bool = False
    support_email: str = Field(
        default="", pattern=r"^$|^[a-zA-Z0-9._+-]+@[a-zA-Z0-9.-]+$"
    )
    client_id: str = ""
    client_secret: SecretStr = SecretStr("")
    factor_key: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def validate_auth(self) -> Self:
        deployed = self.env not in ("local", "test")
        if self.legacy_proof and (
            deployed
            or self.public_signup
            or self.email_enabled
            or self.migration_enabled
            or not re.fullmatch(
                r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.auth0\.com/", self.issuer
            )
        ):
            raise ValueError("Previous-provider proof requires a local Auth0 tenant")
        if (
            (self.issuer or self.email_enabled or self.migration_enabled)
            and not self.factor_key
            and not self.local_identity
        ):
            raise ValueError("Managed registration requires a factor key")
        if self.factor_key:
            Fernet(self.factor_key.get_secret_value())
            if not self.issuer or not re.fullmatch(
                r"https://[a-z0-9.-]+(:[0-9]+)?|http://localhost(:[0-9]+)?", self.origin
            ):
                raise ValueError("Managed factors require an issuer and secure origin")
        if deployed and self.local_identity:
            raise ValueError("Local identity forbidden")
        if deployed and (
            self.db_name != "twerz_" + self.env
            or not self.issuer
            or not re.fullmatch(r"https://[a-z0-9][a-z0-9.-]+", self.origin)
            or any(
                secret.get_secret_value().startswith("synthetic-")
                for secret in (
                    self.runtime_password,
                    self.identity_password,
                    self.client_secret,
                )
            )
            or self.client_secret in (self.runtime_password, self.identity_password)
        ):
            raise ValueError("Managed identity and runtime credentials required")
        if (
            not self.identity_password.get_secret_value().strip()
            or self.identity_password.get_secret_value()
            == self.runtime_password.get_secret_value()
            or (
                deployed
                and self.identity_password.get_secret_value()
                == "synthetic-identity-only"
            )
        ):
            raise ValueError("Separate identity credentials required")
        if self.issuer and (
            (not self.legacy_proof and self.issuer != "https://accounts.google.com")
            or not self.client_id
            or not self.client_secret.get_secret_value()
            or self.local_identity
        ):
            raise ValueError("Invalid OIDC configuration")
        if not self.runtime_password.get_secret_value().strip():
            raise ValueError("Runtime password required")
        return self


class Admin(Settings):
    db_password: SecretStr = Field(min_length=1)
    worker_password: SecretStr = SecretStr("synthetic-worker-only")

    @model_validator(mode="after")
    def separate_credentials(self) -> Self:
        if (
            len(
                {
                    p.get_secret_value()
                    for p in (
                        self.db_password,
                        self.worker_password,
                        self.identity_password,
                        self.runtime_password,
                    )
                }
            )
            != 4
            or (
                self.env in ("staging", "production")
                and any(
                    p.get_secret_value().startswith("synthetic-")
                    for p in (
                        self.db_password,
                        self.worker_password,
                        self.identity_password,
                        self.runtime_password,
                        self.client_secret,
                    )
                )
            )
            or not self.worker_password.get_secret_value().strip()
            or self.worker_password
            in (self.identity_password, self.runtime_password, self.db_password)
        ):
            raise ValueError("Separate worker credentials required")
        return self
