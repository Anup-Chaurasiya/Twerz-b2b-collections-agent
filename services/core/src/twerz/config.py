import re
from typing import Literal, Self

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
    db_host: Literal["127.0.0.1", "db"] = "127.0.0.1"
    integrations: bool = False

    @model_validator(mode="after")
    def no_integrations(self) -> Self:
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
    origin: str = "http://localhost:5173"
    issuer: str = ""
    client_id: str = ""
    client_secret: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def validate_auth(self) -> Self:
        deployed = self.env not in ("local", "test")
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
            not self.issuer.startswith("https://")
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
