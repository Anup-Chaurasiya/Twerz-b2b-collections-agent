from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TWERZ_",
        env_file="../../.env",
        hide_input_in_errors=True,
        extra="ignore",
    )
    env: Literal["local", "test", "production", "staging"]
    db_name: str = Field(
        default="twerz_local", pattern=r"^(twerz_local|twerz_test_[0-9a-f]{32})$"
    )
    db_host: Literal["127.0.0.1", "db"] = "127.0.0.1"
    runtime_password: SecretStr = SecretStr("synthetic-runtime-only")
    identity_password: SecretStr = SecretStr("synthetic-identity-only")
    integrations: bool = False
    local_identity: bool = False
    origin: str = "http://localhost:5173"
    issuer: str = ""
    client_id: str = ""
    client_secret: SecretStr = SecretStr("")

    @model_validator(mode="after")
    def validate_auth(self) -> Self:
        if self.integrations:
            raise ValueError("Integrations disabled")
        deployed = self.env not in ("local", "test")
        if deployed and self.local_identity:
            raise ValueError("Local identity forbidden")
        if deployed and (
            not self.issuer
            or not self.origin.startswith("https://")
            or self.runtime_password.get_secret_value() == "synthetic-runtime-only"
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
