"""Unit tests for coordinate validation, CLI construction and process control."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import locator  # noqa: E402
from config import Config  # noqa: E402


class FakeCompletedProcess:
    """Minimal stand-in for ``subprocess.CompletedProcess``."""

    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


DEVICE_TEXT = """Available devices:
  UDID: 00008030-001A2B3C4D5E6F70
  Device name: Zhangs iPhone
  iOS version: 15.7
"""


def test_validate_coordinates_accepts_boundaries() -> None:
    assert locator.validate_coordinates(-90, -180) == (-90.0, -180.0)
    assert locator.validate_coordinates(90, 180) == (90.0, 180.0)


@pytest.mark.parametrize(
    "lat,lon",
    [(90.1, 0), (-90.1, 0), (0, 180.1), (0, -180.1), (float("nan"), 0), (0, float("inf"))],
)
def test_validate_coordinates_rejects_invalid_values(lat: float, lon: float) -> None:
    with pytest.raises(locator.LocatorError) as raised:
        locator.validate_coordinates(lat, lon)
    assert raised.value.code == locator.ErrorCode.INVALID_COORDINATES


def test_validate_coordinates_rejects_booleans() -> None:
    with pytest.raises(locator.LocatorError):
        locator.validate_coordinates(True, 0)


def test_parse_devices_output_from_text() -> None:
    devices = locator.parse_devices_output(DEVICE_TEXT)
    assert len(devices) == 1
    assert devices[0].udid == "00008030-001A2B3C4D5E6F70"
    assert devices[0].name == "Zhangs iPhone"
    assert devices[0].ios_version == "15.7"


def test_parse_devices_output_from_json() -> None:
    payload = '[{"udid": "ABC123", "name": "iPhone", "ios_version": "15.7.1"}]'
    devices = locator.parse_devices_output(payload)
    assert len(devices) == 1
    assert devices[0].ios_version == "15.7.1"


def test_parse_devices_output_handles_empty_input() -> None:
    assert locator.parse_devices_output("") == []


def test_ios_version_detection() -> None:
    assert locator.ios_major_version("15.7.1") == 15
    assert locator.ios_major_version("") is None
    locator.check_ios_version_supported("15.7")
    locator.check_ios_version_supported("")
    with pytest.raises(locator.LocatorError) as raised:
        locator.check_ios_version_supported("17.0")
    assert raised.value.code == locator.ErrorCode.IOS_VERSION_UNSUPPORTED


def test_build_set_command_uses_positional_coordinates() -> None:
    target = locator.LocationTarget(latitude=39.9087, longitude=116.3975, name="Tiananmen")
    command = locator.build_set_command(target, "UDID-1")
    assert command == [
        "pymobiledevice3",
        "developer",
        "simulate-location",
        "set",
        "--udid",
        "UDID-1",
        "--",
        "39.9087",
        "116.3975",
    ]


def test_build_clear_command() -> None:
    assert locator.build_clear_command() == [
        "pymobiledevice3",
        "developer",
        "simulate-location",
        "clear",
    ]


class LocatorLifecycleTests(unittest.TestCase):
    """Exercise start/stop with a stubbed pymobiledevice3 subprocess layer."""

    def setUp(self) -> None:
        self.config = Config(
            process_poll_interval_seconds=0.0,
            command_timeout_seconds=1.0,
            device_list_timeout_seconds=1.0,
            clear_timeout_seconds=1.0,
            termination_grace_seconds=0.1,
        )
        self.service = locator.Locator(self.config)
        self.target = locator.LocationTarget(latitude=1.0, longitude=2.0, name="Test")

    @patch.object(locator.subprocess, "run")
    @patch.object(locator.shutil, "which", return_value="/usr/local/bin/pymobiledevice3")
    def test_start_reports_early_process_exit(
        self, _which: MagicMock, mock_run: MagicMock
    ) -> None:
        mock_run.return_value = FakeCompletedProcess(stdout=DEVICE_TEXT)
        fake_process = MagicMock()
        fake_process.poll.return_value = 3
        fake_process.stderr = None

        with patch.object(locator.subprocess, "Popen", return_value=fake_process):
            with self.assertRaises(locator.LocatorError) as raised:
                self.service.start(self.target)

        self.assertEqual(raised.exception.code, locator.ErrorCode.INJECTION_FAILED)
        self.assertFalse(self.service.status().enabled)

    @patch.object(locator.subprocess, "run")
    @patch.object(locator.shutil, "which", return_value="/usr/local/bin/pymobiledevice3")
    def test_stop_terminates_process_then_clears(
        self, _which: MagicMock, mock_run: MagicMock
    ) -> None:
        mock_run.return_value = FakeCompletedProcess(stdout=DEVICE_TEXT)
        fake_process = MagicMock()
        fake_process.poll.return_value = None
        fake_process.wait.return_value = 0
        fake_process.stderr = None
        self.service._process = fake_process  # Set up a running injection.
        self.service._status = locator.InjectionStatus(
            enabled=True,
            target=self.target,
            process_alive=True,
            device_udid="UDID-1",
        )

        result = self.service.stop()

        fake_process.terminate.assert_called_once()
        clear_calls = [
            call for call in mock_run.call_args_list
            if "clear" in call.args[0]
        ]
        self.assertEqual(len(clear_calls), 1)
        self.assertFalse(result.enabled)
        self.assertIsNone(result.error)

    @patch.object(locator.subprocess, "run")
    @patch.object(locator.shutil, "which", return_value="/usr/local/bin/pymobiledevice3")
    def test_start_rejects_ios_17(
        self, _which: MagicMock, mock_run: MagicMock
    ) -> None:
        modern_device = DEVICE_TEXT.replace("15.7", "17.1")
        mock_run.return_value = FakeCompletedProcess(stdout=modern_device)
        with self.assertRaises(locator.LocatorError) as raised:
            self.service.start(self.target)
        self.assertEqual(
            raised.exception.code, locator.ErrorCode.IOS_VERSION_UNSUPPORTED
        )

    @patch.object(locator.subprocess, "run")
    @patch.object(locator.shutil, "which", return_value=None)
    def test_start_requires_pymobiledevice3(
        self, _which: MagicMock, _mock_run: MagicMock
    ) -> None:
        with self.assertRaises(locator.LocatorError) as raised:
            self.service.start(self.target)
        self.assertEqual(
            raised.exception.code, locator.ErrorCode.PYMOBILEDEVICE3_MISSING
        )

    def test_status_reflects_unexpected_process_death(self) -> None:
        fake_process = MagicMock()
        fake_process.poll.return_value = 9
        fake_process.stderr = None
        self.service._process = fake_process
        self.service._status = locator.InjectionStatus(
            enabled=True,
            target=self.target,
            process_alive=True,
        )

        snapshot = self.service.status()

        self.assertFalse(snapshot.enabled)
        self.assertFalse(snapshot.process_alive)
        self.assertIn("已退出", snapshot.error or "")


if __name__ == "__main__":
    unittest.main()
