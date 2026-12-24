"""Settings of the probe server, read once from the environment and checked at start."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from papaia_kit.authz import DEFAULT_REVOCATIONS_DIR, REVOCATIONS_DIR_VARIABLE, Trust

DEFAULT_MANIFEST = "/app/papaia-app.yaml"
DEFAULT_DATA_DIR = "/data"
DEFAULT_ALLOWLIST = "/run/papaia/security/azp-allowlist.json"
DEFAULT_AUDIT_DIR = "/run/papaia/security/audit"
FILE_SINK_PREFIX = "file:"


class ConfigError(ValueError):
    """A setting is missing or malformed; the message names the variable, never its value."""


@dataclass(frozen=True)
class Settings:
    manifest: Path
    data_dir: Path
    issuer: str
    jwks_url: str
    allowlist: Path
    trust: Trust
    audit_sink: str
    """``ingest`` (mutual TLS to papaia-audit) or ``file:<absolute path>`` (test stacks)."""
    audit_cert: Path
    audit_key: Path
    audit_ca: Path
    event_url: str | None
    event_secret_file: Path | None
    host: str = "0.0.0.0"  # noqa: S104 - inside the container; the host never publishes it
    port: int = 8000
    revocations_dir: Path = Path(DEFAULT_REVOCATIONS_DIR)
    """Folder of the signed revocation list, mounted by the core."""

    def __post_init__(self) -> None:
        if not self.issuer.startswith("https://") or any(c.isspace() for c in self.issuer):
            raise ConfigError("PROBE_ISSUER must be an https URL")
        _check_url(self.jwks_url, "PROBE_JWKS_URL")
        if self.audit_sink != "ingest":
            if not self.audit_sink.startswith(FILE_SINK_PREFIX):
                raise ConfigError("PROBE_AUDIT_SINK must be 'ingest' or 'file:<absolute path>'")
            if not Path(self.audit_sink.removeprefix(FILE_SINK_PREFIX)).is_absolute():
                raise ConfigError("PROBE_AUDIT_SINK file path must be absolute")
        if (self.event_url is None) != (self.event_secret_file is None):
            raise ConfigError("PROBE_EVENT_URL and PROBE_EVENT_SECRET_FILE go together")
        if self.event_url is not None:
            _check_url(self.event_url, "PROBE_EVENT_URL")
        if not self.data_dir.is_absolute():
            raise ConfigError("PROBE_DATA_DIR must be an absolute path")
        if isinstance(self.port, bool) or not 0 <= self.port <= 65535:  # noqa: PLR2004
            raise ConfigError("PROBE_PORT must be a port number")

    @property
    def audit_file(self) -> Path | None:
        if self.audit_sink.startswith(FILE_SINK_PREFIX):
            return Path(self.audit_sink.removeprefix(FILE_SINK_PREFIX))
        return None

    @property
    def database(self) -> Path:
        return self.data_dir / "probe.db"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        def get(name: str, default: str | None = None) -> str:
            value = env.get(name, "") or default
            if not value:
                raise ConfigError(f"{name} is required")
            return value

        def optional(name: str) -> str | None:
            return env.get(name) or None

        audit_dir = Path(get("PROBE_AUDIT_DIR", DEFAULT_AUDIT_DIR))
        secret = optional("PROBE_EVENT_SECRET_FILE")
        try:
            trust = Trust(get("PROBE_TRUST", Trust.ADDON.value))
            port = int(get("PROBE_PORT", "8000"))
        except ValueError:
            raise ConfigError("PROBE_TRUST or PROBE_PORT is malformed") from None
        return cls(
            manifest=Path(get("PROBE_MANIFEST", DEFAULT_MANIFEST)),
            data_dir=Path(get("PROBE_DATA_DIR", DEFAULT_DATA_DIR)),
            issuer=get("PROBE_ISSUER"),
            jwks_url=get("PROBE_JWKS_URL"),
            allowlist=Path(get("PROBE_ALLOWLIST", DEFAULT_ALLOWLIST)),
            trust=trust,
            audit_sink=get("PROBE_AUDIT_SINK", "ingest"),
            audit_cert=audit_dir / "client.crt",
            audit_key=audit_dir / "client.key",
            audit_ca=audit_dir / "ca.crt",
            event_url=optional("PROBE_EVENT_URL"),
            event_secret_file=Path(secret) if secret else None,
            host=get("PROBE_HOST", "0.0.0.0"),  # noqa: S104 - see Settings.host
            port=port,
            revocations_dir=Path(get(REVOCATIONS_DIR_VARIABLE, DEFAULT_REVOCATIONS_DIR)),
        )


def _check_url(url: str, name: str) -> None:
    parts = urlsplit(url)
    # http only on the internal network of the stack (W-02), never with user info.
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError(f"{name} must be an http or https URL")
    if parts.username or parts.password or parts.fragment:
        raise ConfigError(f"{name} must not carry user information or a fragment")
