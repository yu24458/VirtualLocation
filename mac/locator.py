"""Device discovery and location injection via pymobiledevice3.

The iOS < 17 ``developer simulate-location set`` command is a *long running*
process: the simulated location only stays active while that process lives.
This module therefore owns the child process, drains its stderr, and turns an
unexpected exit into an explicit status that the iOS client can display.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Deque, Dict, List, Optional, Sequence, Tuple

try:  # Support both ``python mac/server.py`` and ``python -m mac.server``.
    from .config import Config
except ImportError:  # pragma: no cover - depends on invocation style
    from config import Config  # type: ignore[no-redef]


class ErrorCode:
    """Stable error codes shared with the iOS client."""

    INVALID_COORDINATES = "INVALID_COORDINATES"
    INVALID_REQUEST = "INVALID_REQUEST"
    PYMOBILEDEVICE3_MISSING = "PYMOBILEDEVICE3_MISSING"
    DEVICE_NOT_CONNECTED = "DEVICE_NOT_CONNECTED"
    DEVICE_NOT_FOUND = "DEVICE_NOT_FOUND"
    DEVICE_LIST_FAILED = "DEVICE_LIST_FAILED"
    IOS_VERSION_UNSUPPORTED = "IOS_VERSION_UNSUPPORTED"
    INJECTION_FAILED = "INJECTION_FAILED"
    CLEAR_FAILED = "CLEAR_FAILED"
    COMMAND_TIMEOUT = "COMMAND_TIMEOUT"
    COMMAND_FAILED = "COMMAND_FAILED"
    MOUNT_FAILED = "MOUNT_FAILED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class LocatorError(Exception):
    """An error with a machine-readable code and a human-readable message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"LocatorError(code={self.code!r}, message={self.message!r})"


@dataclass(frozen=True)
class LocationTarget:
    """A validated target coordinate."""

    latitude: float
    longitude: float
    name: str = ""

    def to_dict(self) -> Dict[str, object]:
        """Return the JSON shape expected by the iOS client."""
        return {"lat": self.latitude, "lon": self.longitude, "name": self.name}


@dataclass(frozen=True)
class DeviceInfo:
    """A USB-connected iOS device reported by usbmuxd."""

    udid: str
    name: str = ""
    ios_version: str = ""

    def to_dict(self) -> Dict[str, str]:
        """Return the JSON representation of a device."""
        return {
            "udid": self.udid,
            "name": self.name,
            "ios_version": self.ios_version,
        }


@dataclass
class InjectionStatus:
    """Snapshot of the current injection process state."""

    enabled: bool = False
    target: Optional[LocationTarget] = None
    process_alive: bool = False
    started_at: Optional[str] = None
    error: Optional[str] = None
    device_udid: Optional[str] = None
    ios_version: Optional[str] = None
    exit_code: Optional[int] = None

    def to_dict(self) -> Dict[str, object]:
        """Return the JSON shape consumed by ``ServerStatusPayload``."""
        return {
            "enabled": self.enabled,
            "target": self.target.to_dict() if self.target is not None else None,
            "target_name": self.target.name if self.target is not None else None,
            "process_alive": self.process_alive,
            "started_at": self.started_at,
            "error": self.error,
            "device_udid": self.device_udid,
            "ios_version": self.ios_version,
            "exit_code": self.exit_code,
        }


def utc_now() -> str:
    """Return the current UTC time in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def validate_coordinates(latitude: object, longitude: object) -> Tuple[float, float]:
    """Validate and normalise latitude/longitude values.

    Args:
        latitude: A numeric latitude value.
        longitude: A numeric longitude value.

    Returns:
        A tuple of validated floats.

    Raises:
        LocatorError: If either value is not finite or outside its legal range.
    """
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        raise LocatorError(ErrorCode.INVALID_COORDINATES, "经纬度必须是数字。")
    try:
        lat = float(latitude)  # type: ignore[arg-type]
        lon = float(longitude)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise LocatorError(ErrorCode.INVALID_COORDINATES, "经纬度必须是数字。")
    if not math.isfinite(lat) or lat < -90.0 or lat > 90.0:
        raise LocatorError(ErrorCode.INVALID_COORDINATES, "纬度必须在 -90 到 90 之间。")
    if not math.isfinite(lon) or lon < -180.0 or lon > 180.0:
        raise LocatorError(ErrorCode.INVALID_COORDINATES, "经度必须在 -180 到 180 之间。")
    return lat, lon


_UDID_RE = re.compile(r"\b([0-9a-fA-F]{8}-[0-9a-fA-F]{8,}|[0-9a-fA-F]{24,40})\b")
_NAME_RE = re.compile(r"(?:device\s*)?name\s*[:=]\s*([^,|\n]+)", re.IGNORECASE)
_VERSION_RE = re.compile(
    r"(?:(?:ios|os|product|software)\s*)?version\s*[:=]\s*([0-9][0-9.]*)",
    re.IGNORECASE,
)


def parse_devices_output(text: str) -> List[DeviceInfo]:
    """Parse ``pymobiledevice3 usbmux list`` output.

    Both JSON output (preferred) and the human-readable text output are
    supported so the service keeps working across pymobiledevice3 releases.

    Args:
        text: Raw stdout/stderr from the usbmux command.

    Returns:
        A list of discovered devices, possibly empty.
    """
    if not text:
        return []

    payload: object = None
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        payload = None

    if isinstance(payload, dict):
        payload = payload.get("devices", [])
    if isinstance(payload, list):
        json_devices: List[DeviceInfo] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            udid = str(item.get("udid") or item.get("identifier") or "").strip()
            name = str(item.get("name") or item.get("device_name") or "").strip()
            version = str(
                item.get("ios_version")
                or item.get("product_version")
                or item.get("version")
                or ""
            ).strip()
            if udid:
                json_devices.append(DeviceInfo(udid=udid, name=name, ios_version=version))
        if json_devices:
            return json_devices

    devices: List[DeviceInfo] = []
    current: Optional[DeviceInfo] = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        udid_match = _UDID_RE.search(stripped)
        name_match = _NAME_RE.search(stripped)
        version_match = _VERSION_RE.search(stripped)

        if udid_match is not None:
            udid = udid_match.group(1)
            if current is not None and current.udid != udid:
                devices.append(current)
            current = DeviceInfo(
                udid=udid,
                name=name_match.group(1).strip() if name_match else "",
                ios_version=version_match.group(1) if version_match else "",
            )
            continue

        if current is None:
            continue
        if name_match is not None and not current.name:
            current = replace(current, name=name_match.group(1).strip())
        if version_match is not None and not current.ios_version:
            current = replace(current, ios_version=version_match.group(1))

    if current is not None:
        devices.append(current)
    return devices


def ios_major_version(version: str) -> Optional[int]:
    """Extract the major component from a version string such as ``15.7.1``."""
    match = re.search(r"(\d+)", version or "")
    if match is None:
        return None
    return int(match.group(1))


def check_ios_version_supported(version: str) -> None:
    """Reject iOS 17+, which requires a different (RSD tunnel) workflow.

    An empty version is tolerated: the device was detected but did not report
    its OS version, so we let the underlying command decide.
    """
    major = ios_major_version(version)
    if major is not None and major >= 17:
        raise LocatorError(
            ErrorCode.IOS_VERSION_UNSUPPORTED,
            "iOS 17 及以上需要通过 RSD 隧道注入，本项目仅支持 iOS 15.7。",
        )


def _format_coordinate(value: float) -> str:
    """Format a coordinate without losing meaningful precision."""
    return str(float(value))


def build_set_command(
    target: LocationTarget,
    udid: str = "",
    executable: str = "pymobiledevice3",
) -> List[str]:
    """Build the ``simulate-location set`` command.

    The coordinate arguments MUST stay positional after ``--``; this is the
    syntax accepted by pymobiledevice3 on iOS 15.7.
    """
    command: List[str] = [executable, "developer", "simulate-location", "set"]
    if udid:
        command.extend(["--udid", udid])
    command.extend(["--", _format_coordinate(target.latitude), _format_coordinate(target.longitude)])
    return command


def build_clear_command(udid: str = "", executable: str = "pymobiledevice3") -> List[str]:
    """Build the ``simulate-location clear`` command."""
    command: List[str] = [executable, "developer", "simulate-location", "clear"]
    if udid:
        command.extend(["--udid", udid])
    return command


def build_devices_command(executable: str = "pymobiledevice3") -> List[str]:
    """Build the ``usbmux list`` command."""
    return [executable, "usbmux", "list"]


def build_mount_command(executable: str = "pymobiledevice3") -> List[str]:
    """Build the developer disk image mount command."""
    return [executable, "mounter", "auto-mount"]


class Locator:
    """Owns pymobiledevice3 subprocesses and exposes a thread-safe state."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._lock = threading.RLock()
        self._process: Optional[subprocess.Popen] = None
        self._status = InjectionStatus()
        self._stderr_buffer: Deque[str] = deque(maxlen=max(1, config.stderr_history_lines))
        self._stderr_thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    # Basic command helpers
    # ------------------------------------------------------------------
    def pymobiledevice3_available(self) -> bool:
        """Return whether the pymobiledevice3 executable can be found."""
        return shutil.which(self._config.pymobiledevice3) is not None

    def _require_pymobiledevice3(self) -> None:
        if not self.pymobiledevice3_available():
            raise LocatorError(
                ErrorCode.PYMOBILEDEVICE3_MISSING,
                "未找到 pymobiledevice3，请在 Mac 上运行 scripts/setup_mac.sh。",
            )

    def _run(
        self,
        arguments: Sequence[str],
        timeout: float,
        failure_code: str = ErrorCode.COMMAND_FAILED,
    ) -> subprocess.CompletedProcess:
        """Run a short-lived command with a hard timeout."""
        try:
            completed = subprocess.run(
                list(arguments),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError:
            raise LocatorError(
                ErrorCode.PYMOBILEDEVICE3_MISSING,
                "未找到 pymobiledevice3，请在 Mac 上运行 scripts/setup_mac.sh。",
            )
        except subprocess.TimeoutExpired:
            raise LocatorError(
                ErrorCode.COMMAND_TIMEOUT,
                f"命令执行超时（{timeout:g} 秒）：{' '.join(arguments)}",
            )
        except OSError as exc:
            raise LocatorError(failure_code, f"命令启动失败：{exc}")
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise LocatorError(
                failure_code,
                detail or f"命令退出码 {completed.returncode}：{' '.join(arguments)}",
            )
        return completed

    def _stderr_tail(self) -> str:
        """Return the most recent stderr lines as a single string."""
        with self._lock:
            return " | ".join(line for line in self._stderr_buffer if line.strip())

    def _drain_stderr(self, process: subprocess.Popen) -> None:
        """Continuously drain stderr so a chatty child cannot block on a pipe."""
        stream = process.stderr
        if stream is None:
            return
        try:
            for raw_line in stream:
                line = raw_line.rstrip("\r\n")
                if not line:
                    continue
                with self._lock:
                    self._stderr_buffer.append(line)
        except (OSError, ValueError):
            return

    # ------------------------------------------------------------------
    # Device discovery
    # ------------------------------------------------------------------
    def list_devices(self) -> List[DeviceInfo]:
        """List USB-connected devices, raising a coded error on failure."""
        self._require_pymobiledevice3()
        completed = self._run(
            build_devices_command(self._config.pymobiledevice3),
            timeout=self._config.device_list_timeout_seconds,
            failure_code=ErrorCode.DEVICE_LIST_FAILED,
        )
        devices = parse_devices_output(completed.stdout or "")
        if not devices:
            devices = parse_devices_output(completed.stderr or "")
        return devices

    def health(self) -> Dict[str, object]:
        """Return a non-throwing health snapshot."""
        device_count = 0
        try:
            device_count = len(self.list_devices())
        except LocatorError:
            device_count = 0
        return {
            "status": "ok",
            "pymobiledevice3_available": self.pymobiledevice3_available(),
            "device_count": device_count,
            "selected_udid": self._config.device_udid or None,
            "server_time": utc_now(),
        }

    def _resolve_device(self) -> DeviceInfo:
        """Select the configured device or the first connected device."""
        devices = self.list_devices()
        if not devices:
            raise LocatorError(
                ErrorCode.DEVICE_NOT_CONNECTED,
                "未检测到 USB 连接的 iPhone，请连接设备并点按“信任此电脑”。",
            )
        configured = self._config.device_udid.lower()
        if configured:
            for device in devices:
                if device.udid.lower() == configured:
                    return device
            raise LocatorError(
                ErrorCode.DEVICE_NOT_FOUND,
                "未找到配置中指定的设备 UDID，请检查 VL_DEVICE_UDID。",
            )
        return devices[0]

    def mount_developer_image(self) -> None:
        """Mount the developer disk image required by iOS < 17 injection."""
        self._require_pymobiledevice3()
        self._run(
            build_mount_command(self._config.pymobiledevice3),
            timeout=self._config.mount_timeout_seconds,
            failure_code=ErrorCode.MOUNT_FAILED,
        )

    # ------------------------------------------------------------------
    # Process lifecycle
    # ------------------------------------------------------------------
    def _terminate_process_locked(self) -> None:
        """Terminate the current injection child process (lock must be held)."""
        process = self._process
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=self._config.termination_grace_seconds)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=self._config.termination_grace_seconds)
        self._process = None
        thread = self._stderr_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._stderr_thread = None

    def start(self, target: LocationTarget) -> InjectionStatus:
        """Start (or replace) the location injection process.

        Args:
            target: Validated target coordinate.

        Returns:
            The new injection status.

        Raises:
            LocatorError: On invalid input, missing tooling, unsupported OS,
                missing device, or an injection command that exits early.
        """
        lat, lon = validate_coordinates(target.latitude, target.longitude)
        normalised = LocationTarget(latitude=lat, longitude=lon, name=target.name)
        self._require_pymobiledevice3()

        with self._lock:
            device = self._resolve_device()
            check_ios_version_supported(device.ios_version)
            # Replacing a target must stop the previous long-running process first.
            self._terminate_process_locked()
            self._stderr_buffer.clear()

            command = build_set_command(normalised, device.udid, self._config.pymobiledevice3)
            try:
                process = subprocess.Popen(
                    command,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                )
            except FileNotFoundError:
                raise LocatorError(
                    ErrorCode.PYMOBILEDEVICE3_MISSING,
                    "未找到 pymobiledevice3，请在 Mac 上运行 scripts/setup_mac.sh。",
                )
            except OSError as exc:
                raise LocatorError(
                    ErrorCode.INJECTION_FAILED,
                    f"无法启动定位注入进程：{exc}",
                )

            self._process = process
            self._stderr_thread = threading.Thread(
                target=self._drain_stderr,
                args=(process,),
                daemon=True,
                name="vl-stderr-reader",
            )
            self._stderr_thread.start()

            # Give a failing command a short window to fail so the client gets a
            # precise error instead of a misleading "started" status.
            time.sleep(self._config.process_poll_interval_seconds)
            exit_code = process.poll()
            if exit_code is not None:
                detail = self._stderr_tail()
                self._process = None
                self._status = InjectionStatus(
                    target=normalised,
                    error=detail or f"注入进程退出码 {exit_code}",
                    device_udid=device.udid,
                    ios_version=device.ios_version,
                    exit_code=exit_code,
                )
                raise LocatorError(
                    ErrorCode.INJECTION_FAILED,
                    detail or f"注入进程意外退出（退出码 {exit_code}）。",
                )

            self._status = InjectionStatus(
                enabled=True,
                target=normalised,
                process_alive=True,
                started_at=utc_now(),
                device_udid=device.udid,
                ios_version=device.ios_version,
            )
            return self._status

    def stop(self) -> InjectionStatus:
        """Terminate the injection process and run ``clear`` as a fallback."""
        with self._lock:
            had_process = self._process is not None
            previous = self._status
            self._terminate_process_locked()

            clear_error: Optional[str] = None
            if had_process or previous.target is not None:
                try:
                    self._run(
                        build_clear_command(
                            previous.device_udid or "", self._config.pymobiledevice3
                        ),
                        timeout=self._config.clear_timeout_seconds,
                        failure_code=ErrorCode.CLEAR_FAILED,
                    )
                except LocatorError as exc:
                    clear_error = f"清除模拟定位失败：{exc.message}"

            self._status = InjectionStatus(
                enabled=False,
                error=clear_error,
                device_udid=previous.device_udid,
                ios_version=previous.ios_version,
            )
            return self._status

    def status(self) -> InjectionStatus:
        """Return the current status, reflecting unexpected process death."""
        with self._lock:
            process = self._process
            if process is not None:
                exit_code = process.poll()
                if exit_code is not None:
                    self._process = None
                    self._status.process_alive = False
                    self._status.enabled = False
                    self._status.exit_code = exit_code
                    detail = self._stderr_tail()
                    suffix = f"：{detail}" if detail else ""
                    self._status.error = (
                        f"注入进程已退出（退出码 {exit_code}）{suffix}"
                    )
                else:
                    self._status.process_alive = True
                    self._status.enabled = self._status.target is not None
            return self._status
