"""Configuration for the VirtualLocation Mac companion service.

All values can be overridden through environment variables prefixed with ``VL_``.
A ``.env`` file is not parsed by the service itself; source ``config.sample.env``
from the shell (or use the provided setup script) before starting the server.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MAC_ROOT = Path(__file__).resolve().parent


def _env_str(environ: Mapping[str, str], name: str, default: str) -> str:
    """Return a non-empty string environment value or the given default."""
    value = environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _env_int(environ: Mapping[str, str], name: str, default: int) -> int:
    """Return an integer environment value, falling back on invalid input."""
    value = environ.get(name)
    if value is None or value.strip() == "":
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def _env_float(environ: Mapping[str, str], name: str, default: float) -> float:
    """Return a float environment value, falling back on invalid input."""
    value = environ.get(name)
    if value is None or value.strip() == "":
        return default
    try:
        return float(value.strip())
    except ValueError:
        return default


def _env_bool(environ: Mapping[str, str], name: str, default: bool) -> bool:
    """Return a boolean environment value accepting common truthy spellings."""
    value = environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    """Immutable runtime configuration for the injection service."""

    host: str = "0.0.0.0"
    port: int = 8765
    device_udid: str = ""
    pymobiledevice3: str = "pymobiledevice3"
    command_timeout_seconds: float = 30.0
    clear_timeout_seconds: float = 15.0
    device_list_timeout_seconds: float = 15.0
    mount_timeout_seconds: float = 120.0
    process_poll_interval_seconds: float = 0.25
    termination_grace_seconds: float = 3.0
    stderr_history_lines: int = 20
    default_tolerance_meters: float = 500.0
    auto_mount: bool = False
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None) -> "Config":
        """Build a configuration instance from an environment mapping."""
        env: Mapping[str, str] = environ if environ is not None else os.environ
        return cls(
            host=_env_str(env, "VL_HOST", "0.0.0.0"),
            port=_env_int(env, "VL_PORT", 8765),
            device_udid=_env_str(env, "VL_DEVICE_UDID", ""),
            pymobiledevice3=_env_str(env, "VL_PYMOBILEDEVICE3", "pymobiledevice3"),
            command_timeout_seconds=_env_float(env, "VL_COMMAND_TIMEOUT", 30.0),
            clear_timeout_seconds=_env_float(env, "VL_CLEAR_TIMEOUT", 15.0),
            device_list_timeout_seconds=_env_float(env, "VL_DEVICE_LIST_TIMEOUT", 15.0),
            mount_timeout_seconds=_env_float(env, "VL_MOUNT_TIMEOUT", 120.0),
            process_poll_interval_seconds=_env_float(env, "VL_POLL_INTERVAL", 0.25),
            termination_grace_seconds=_env_float(env, "VL_TERMINATION_GRACE", 3.0),
            stderr_history_lines=_env_int(env, "VL_STDERR_HISTORY", 20),
            default_tolerance_meters=_env_float(env, "VL_TOLERANCE_METERS", 500.0),
            auto_mount=_env_bool(env, "VL_AUTO_MOUNT", False),
            log_level=_env_str(env, "VL_LOG_LEVEL", "INFO").upper(),
        )
