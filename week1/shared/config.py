"""Typed settings loaded from the environment / week1/.env with fail-fast validation."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

WEEK1_DIR = Path(__file__).resolve().parents[1]
OUTPUTS_DIR = WEEK1_DIR / "outputs"

# https://<account>.services.ai.azure.com/api/projects/<project>  (Foundry *project* endpoint)
_PROJECT_ENDPOINT_RE = re.compile(
    r"^https://(?P<account>[a-z0-9][a-z0-9-]*)\.services\.ai\.azure\.com/api/projects/(?P<project>[A-Za-z0-9._-]+)/?$"
)


class ConfigError(ValueError):
    """Raised when required configuration is missing or malformed."""


@dataclass(frozen=True)
class Settings:
    project_endpoint: str
    model_default: str
    model_flagship: str
    model_router: str
    model_judge: str

    @property
    def account(self) -> str:
        """Foundry resource (account) name parsed from the project endpoint."""
        m = _PROJECT_ENDPOINT_RE.match(self.project_endpoint)
        assert m is not None  # validated in load_settings
        return m.group("account")


def load_settings(env: Mapping[str, str] | None = None, *, dotenv: bool = True) -> Settings:
    """Build Settings. Pass `env` (and dotenv=False) in tests to stay hermetic."""
    if env is None:
        if dotenv:
            load_dotenv(WEEK1_DIR / ".env")
        env = os.environ

    endpoint = env.get("AZURE_AI_PROJECT_ENDPOINT", "").strip()
    if not endpoint:
        raise ConfigError(
            "AZURE_AI_PROJECT_ENDPOINT is not set. Copy week1/.env.example to week1/.env and fill it in."
        )
    if "<" in endpoint or not _PROJECT_ENDPOINT_RE.match(endpoint):
        raise ConfigError(
            "AZURE_AI_PROJECT_ENDPOINT must look like "
            "https://<resource>.services.ai.azure.com/api/projects/<project> "
            f"(got {endpoint!r})."
        )

    def model(var: str, default: str) -> str:
        value = env.get(var, "").strip() or default
        if "<" in value:
            raise ConfigError(f"{var} still contains a placeholder: {value!r}")
        return value

    return Settings(
        project_endpoint=endpoint.rstrip("/"),
        model_default=model("WEEK1_MODEL_DEFAULT", "gpt-5.4-mini"),
        model_flagship=model("WEEK1_MODEL_FLAGSHIP", "gpt-5.4"),
        model_router=model("WEEK1_MODEL_ROUTER", "model-router"),
        model_judge=model("WEEK1_MODEL_JUDGE", "gpt-5.4"),
    )
