"""Development configuration.

Phase 1 runs with synthetic data only. Employee sign-in (U-01) and adapter
authentication (U-02) are undecided, so the only credentials that exist are the local
stubs below. Settings refuse to load for any other environment.
"""

from __future__ import annotations

import os
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from app.core import synthetic
from app.core.contract import REPOSITORY
from app.core.contract import models as m

DEVELOPMENT = "development"
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")

# What the implemented read operations need. Not a role: bundles are undecided (U-05).
STUB_PERMISSIONS = (
    m.Permission.COMMUNICATION_READ,
    m.Permission.COMMUNICATION_READ_ORIGINAL,
    m.Permission.REQUEST_READ,
    m.Permission.CATALOG_READ,
)

_NAMESPACE = uuid.UUID("8f0d1f5e-3c1b-4b2e-9a53-1f4f3b6f0c11")


class ConfigError(Exception):
    pass


def stable_id(name: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, name)


@dataclass(frozen=True)
class AdapterCredential:
    """Development stand-in: one token binds one yard, integration and channel."""

    token: str
    yard_id: uuid.UUID
    integration_id: uuid.UUID


@dataclass(frozen=True)
class EmployeePrincipal:
    """Development stand-in for a signed-in employee."""

    token: str
    user_id: uuid.UUID
    display_name: str
    memberships: Mapping[uuid.UUID, tuple[m.Permission, ...]]
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))


@dataclass(frozen=True)
class Settings:
    environment: str
    database_path: Path
    adapters: tuple[AdapterCredential, ...]
    employees: tuple[EmployeePrincipal, ...]
    auto_process: bool = True
    isolate_parser: bool = True
    allowed_clients: tuple[str, ...] = ("127.0.0.1", "::1")
    # Contract section 3 creates a flagged draft for 'uncertain' mail; U-13 is still open.
    draft_for_uncertain: bool = True

    def __post_init__(self):
        if self.environment != DEVELOPMENT:
            raise ConfigError(
                "Only APP_ENV=development is supported: authentication (U-01, U-02) and "
                "retention (U-04) are undecided."
            )
        tokens = [c.token for c in self.adapters] + [e.token for e in self.employees]
        if any(len(token) < 16 for token in tokens) or len(tokens) != len(set(tokens)):
            raise ConfigError("development tokens must be distinct, 16 characters or more")


def development_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """One employee and one adapter for the first synthetic yard.

    Tokens come from the environment or are generated for this process; none is committed."""
    env = os.environ if environ is None else environ
    yard_id = uuid.UUID(synthetic.yards()[0]["yard_id"])
    return Settings(
        environment=env.get("APP_ENV", DEVELOPMENT),
        database_path=Path(
            env.get("CC_SQLITE_PATH") or REPOSITORY / "var" / "counter_copilot_dev.sqlite3"
        ),
        adapters=(
            AdapterCredential(
                token=env.get("CC_DEV_ADAPTER_TOKEN") or secrets.token_urlsafe(24),
                yard_id=yard_id,
                integration_id=stable_id("integration:synthetic-email:1"),
            ),
        ),
        employees=(
            EmployeePrincipal(
                token=env.get("CC_DEV_EMPLOYEE_TOKEN") or secrets.token_urlsafe(24),
                user_id=stable_id("user:local-developer"),
                display_name="Local Developer (Synthetic)",
                memberships={yard_id: STUB_PERMISSIONS},
            ),
        ),
        auto_process=env.get("CC_AUTO_PROCESS", "1") != "0",
    )
