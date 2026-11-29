"""Configuration loaded from environment variables (set via docker-compose)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import List, Optional

VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
VALID_PROTOCOLS = ("udp", "tcp")
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class ConfigError(ValueError):
    """Raised when the configuration is invalid."""


def _env(name: str, default: Optional[str] = None) -> Optional[str]:
    """Read an env var. NAME_FILE (docker secrets) takes precedence over NAME."""
    file_path = os.environ.get(f"{name}_FILE")
    if file_path:
        try:
            with open(file_path, "r", encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError as exc:
            raise ConfigError(f"Cannot read {name}_FILE ({file_path}): {exc}") from exc
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _bool(name: str, default: bool) -> bool:
    value = _env(name)
    if value is None:
        return default
    if value.lower() in ("1", "true", "yes", "on", "y"):
        return True
    if value.lower() in ("0", "false", "no", "off", "n"):
        return False
    raise ConfigError(f"{name} must be a boolean (true/false), got '{value}'")


def _int(name: str, default: int, minimum: int = 0) -> int:
    value = _env(name)
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got '{value}'") from exc
    if number < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {number}")
    return number


def _size(name: str, default: int) -> int:
    """Parse sizes like 100MB, 512K, 1G or a plain number of bytes."""
    value = _env(name)
    if value is None:
        return default
    match = re.fullmatch(r"(\d+)\s*([KMG]?)B?", value.upper())
    if not match:
        raise ConfigError(f"{name} must be a size like 100MB, got '{value}'")
    multiplier = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[match.group(2)]
    return int(match.group(1)) * multiplier


def _level(name: str, default: str) -> str:
    value = (_env(name) or default).upper()
    if value == "WARN":
        value = "WARNING"
    if value not in VALID_LOG_LEVELS:
        raise ConfigError(f"{name} must be one of {', '.join(VALID_LOG_LEVELS)}, got '{value}'")
    return value


def parse_update_times(raw: str) -> List[tuple]:
    """'03:00, 15:30' -> [(3, 0), (15, 30)] (sorted, unique)."""
    times = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        match = _TIME_RE.match(part)
        if not match:
            raise ConfigError(f"UPDATE_TIME entry '{part}' is not a valid 24h time (HH:MM)")
        times.add((int(match.group(1)), int(match.group(2))))
    if not times:
        raise ConfigError("UPDATE_TIME must contain at least one HH:MM time")
    return sorted(times)


@dataclass
class Config:
    opnsense_url: str
    opnsense_api_key: str
    opnsense_api_secret: str
    opnsense_verify_ssl: bool = True
    opnsense_ca_bundle: Optional[str] = None
    opnsense_client_uuids: List[str] = field(default_factory=list)
    opnsense_description_filter: Optional[str] = None

    nordvpn_api_url: str = "https://api.nordvpn.com/v1"
    nordvpn_protocol: str = "udp"
    nordvpn_server_group: Optional[str] = "legacy_standard"
    max_servers: int = 5
    remote_port: Optional[int] = None

    update_times: List[tuple] = field(default_factory=lambda: [(4, 0)])
    run_on_startup: bool = True
    dry_run: bool = False
    http_timeout: int = 30
    http_retries: int = 3

    log_file: Optional[str] = "/logs/opnsense-nordvpn-sync.log"
    log_level: str = "INFO"
    console_log_level: str = "INFO"
    log_max_bytes: int = 100 * 1024 * 1024
    log_backup_count: int = 9

    @classmethod
    def from_env(cls) -> "Config":
        errors = []

        def required(name: str) -> str:
            value = _env(name)
            if not value:
                errors.append(f"{name} is required")
                return ""
            return value

        url = required("OPNSENSE_URL").rstrip("/")
        key = required("OPNSENSE_API_KEY")
        secret = required("OPNSENSE_API_SECRET")
        if errors:
            raise ConfigError("; ".join(errors))
        if not url.lower().startswith(("http://", "https://")):
            raise ConfigError("OPNSENSE_URL must start with http:// or https://")

        protocol = (_env("NORDVPN_PROTOCOL", "udp") or "udp").lower()
        if protocol not in VALID_PROTOCOLS:
            raise ConfigError(f"NORDVPN_PROTOCOL must be 'udp' or 'tcp', got '{protocol}'")

        max_servers = _int("MAX_SERVERS", 5, minimum=1)
        if max_servers > 5:
            raise ConfigError("MAX_SERVERS may not be larger than 5")

        remote_port_raw = _env("REMOTE_PORT")
        remote_port = None
        if remote_port_raw:
            remote_port = _int("REMOTE_PORT", 0, minimum=1)
            if remote_port > 65535:
                raise ConfigError("REMOTE_PORT must be between 1 and 65535")

        group = _env("NORDVPN_SERVER_GROUP", "legacy_standard")
        if group and group.lower() in ("none", "any", "-"):
            group = None

        uuids = [u.strip() for u in (_env("OPNSENSE_CLIENT_UUIDS", "") or "").split(",") if u.strip()]

        desc_filter = _env("OPNSENSE_DESCRIPTION_FILTER")
        if desc_filter:
            try:
                re.compile(desc_filter)
            except re.error as exc:
                raise ConfigError(f"OPNSENSE_DESCRIPTION_FILTER is not a valid regex: {exc}") from exc

        log_file = _env("LOG_FILE", "/logs/opnsense-nordvpn-sync.log")
        if log_file and log_file.lower() in ("none", "off", "-"):
            log_file = None

        return cls(
            opnsense_url=url,
            opnsense_api_key=key,
            opnsense_api_secret=secret,
            opnsense_verify_ssl=_bool("OPNSENSE_VERIFY_SSL", True),
            opnsense_ca_bundle=_env("OPNSENSE_CA_BUNDLE"),
            opnsense_client_uuids=uuids,
            opnsense_description_filter=desc_filter,
            nordvpn_api_url=(_env("NORDVPN_API_URL", "https://api.nordvpn.com/v1") or "").rstrip("/"),
            nordvpn_protocol=protocol,
            nordvpn_server_group=group,
            max_servers=max_servers,
            remote_port=remote_port,
            update_times=parse_update_times(_env("UPDATE_TIME", "04:00") or "04:00"),
            run_on_startup=_bool("RUN_ON_STARTUP", True),
            dry_run=_bool("DRY_RUN", False),
            http_timeout=_int("HTTP_TIMEOUT", 30, minimum=1),
            http_retries=_int("HTTP_RETRIES", 3, minimum=1),
            log_file=log_file,
            log_level=_level("LOG_LEVEL", "INFO"),
            console_log_level=_level("CONSOLE_LOG_LEVEL", _env("LOG_LEVEL", "INFO") or "INFO"),
            log_max_bytes=_size("LOG_MAX_SIZE", 100 * 1024 * 1024),
            log_backup_count=_int("LOG_BACKUP_COUNT", 9, minimum=0),
        )

    def summary(self) -> str:
        times = ", ".join(f"{h:02d}:{m:02d}" for h, m in self.update_times)
        return (
            f"opnsense_url={self.opnsense_url} verify_ssl={self.opnsense_verify_ssl} "
            f"client_uuids={self.opnsense_client_uuids or 'auto'} "
            f"description_filter={self.opnsense_description_filter or '-'} "
            f"protocol={self.nordvpn_protocol} group={self.nordvpn_server_group or 'any'} "
            f"max_servers={self.max_servers} remote_port={self.remote_port or '-'} "
            f"update_times=[{times}] run_on_startup={self.run_on_startup} dry_run={self.dry_run} "
            f"log_file={self.log_file or 'disabled'} log_level={self.log_level} "
            f"console_log_level={self.console_log_level} "
            f"log_max_bytes={self.log_max_bytes} log_backup_count={self.log_backup_count}"
        )
