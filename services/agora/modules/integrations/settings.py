"""Integrations settings, read from AGORA_INTEGRATIONS_* environment variables (module-local, like neutralground;
core Settings is left alone). `AGORA_INTEGRATIONS_LIVE=1` (read in clients_more.live) still switches real clients on.

- AGORA_INTEGRATIONS_CONTACT_EMAIL: a monitored operator address sent to OpenAlex/Crossref as the polite-pool
  contact (User-Agent and `mailto`). Required when live clients run in production; the old placeholder is gone.
- AGORA_INTEGRATIONS_OPENALEX_API_KEY: the operator's OpenAlex key (free account). Secret: never logged, never
  returned by any route; sent only to api.openalex.org (see clients.openalex_auth_params).
"""
from __future__ import annotations

import re

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from agora.core.config import get_settings

_EMAIL = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[A-Za-z]{2,}$")
_FAKE_DOMAINS = ("invalid", "example", "localhost", "test", "example.com", "example.org", "example.net")


class IntegrationsConfigError(RuntimeError):
    """Live imports are on in production but the operator contact address is missing or a placeholder."""


class IntegrationsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGORA_INTEGRATIONS_", extra="ignore")

    contact_email: str = ""
    openalex_api_key: SecretStr = SecretStr("")


def load() -> IntegrationsSettings:
    return IntegrationsSettings()


def is_real_contact(value: str) -> bool:
    v = (value or "").strip()
    if not _EMAIL.match(v):
        return False
    domain = v.rsplit("@", 1)[1].lower()
    return domain not in _FAKE_DOMAINS and domain.rsplit(".", 1)[-1] not in ("invalid", "example", "test", "localhost")


def contact_email() -> str:
    """The configured contact address, or "" (dev/test only: no contact is sent rather than a placeholder)."""
    v = load().contact_email.strip()
    return v if is_real_contact(v) else ""


def config_problems(live: bool) -> list[str]:
    """Used by get_client and available to the production start-up check. Empty when fine."""
    if live and get_settings().is_production and not contact_email():
        return [("AGORA_INTEGRATIONS_CONTACT_EMAIL must be a real, monitored address when AGORA_INTEGRATIONS_LIVE=1 "
                 "in production (OpenAlex and Crossref are told who is calling)")]
    return []


def require_config(live: bool) -> None:
    problems = config_problems(live)
    if problems:
        raise IntegrationsConfigError(problems[0])
