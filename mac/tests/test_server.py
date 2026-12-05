"""Endpoint contract tests for the Mac companion service."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import locator  # noqa: E402
from server import create_app  # noqa: E402


class FakeLocator:
    """Duck-typed locator used to keep tests independent of pymobiledevice3."""

    def __init__(self) -> None:
        self.status_value = locator.InjectionStatus()
        self.devices_value: List[locator.DeviceInfo] = []
        self.start_error: Optional[locator.LocatorError] = None
        self.last_target: Optional[locator.LocationTarget] = None
        self.stop_called = False

    def health(self) -> Dict[str, Any]:
        """Return a fixed health snapshot."""
        return {
            "status": "ok",
            "pymobiledevice3_available": True,
            "device_count": len(self.devices_value),
            "selected_udid": None,
        }

    def list_devices(self) -> List[locator.DeviceInfo]:
        """Return the configured devices."""
        return self.devices_value

    def status(self) -> locator.InjectionStatus:
        """Return the configured status."""
        return self.status_value

    def start(self, target: locator.LocationTarget) -> locator.InjectionStatus:
        """Record the target and return the new status."""
        if self.start_error is not None:
            raise self.start_error
        self.last_target = target
        self.status_value = locator.InjectionStatus(
            enabled=True,
            target=target,
            process_alive=True,
            device_udid="UDID-1",
            ios_version="15.7",
        )
        return self.status_value

    def stop(self) -> locator.InjectionStatus:
        """Record the stop call and return a cleared status."""
        self.stop_called = True
        self.status_value = locator.InjectionStatus()
        return self.status_value


@pytest.fixture()
def service() -> FakeLocator:
    """Create a fresh fake locator for each test."""
    return FakeLocator()


@pytest.fixture()
def client(service: FakeLocator) -> TestClient:
    """Create a test client wired to the fake locator."""
    return TestClient(create_app(locator=service))  # type: ignore[arg-type]


def test_health_envelope(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["error"] is None
    assert body["data"]["pymobiledevice3_available"] is True


def test_devices_envelope(client: TestClient, service: FakeLocator) -> None:
    service.devices_value = [
        locator.DeviceInfo(udid="UDID-1", name="iPhone", ios_version="15.7")
    ]
    response = client.get("/devices")
    assert response.status_code == 200
    body = response.json()
    assert body["data"]["devices"][0]["udid"] == "UDID-1"
    assert body["data"]["devices"][0]["ios_version"] == "15.7"


def test_status_envelope(client: TestClient, service: FakeLocator) -> None:
    service.status_value = locator.InjectionStatus(
        enabled=True,
        target=locator.LocationTarget(latitude=1.0, longitude=2.0, name="Point"),
        process_alive=True,
    )
    response = client.get("/status")
    body = response.json()
    assert body["ok"] is True
    assert body["data"]["enabled"] is True
    assert body["data"]["target"]["lat"] == 1.0
    assert body["data"]["target_name"] == "Point"


def test_post_location_success(client: TestClient, service: FakeLocator) -> None:
    response = client.post(
        "/location", json={"lat": 39.9087, "lon": 116.3975, "name": "Tiananmen"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["data"]["enabled"] is True
    assert service.last_target is not None
    assert service.last_target.name == "Tiananmen"


def test_post_location_rejects_invalid_coordinates(
    client: TestClient, service: FakeLocator
) -> None:
    response = client.post("/location", json={"lat": 120.0, "lon": 0.0})
    assert response.status_code == 400
    body = response.json()
    assert body["ok"] is False
    assert body["error"]["code"] == locator.ErrorCode.INVALID_COORDINATES
    assert service.last_target is None


def test_post_location_rejects_missing_fields(client: TestClient) -> None:
    response = client.post("/location", json={"lat": 1.0})
    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == locator.ErrorCode.INVALID_REQUEST


def test_post_location_maps_unsupported_ios(
    client: TestClient, service: FakeLocator
) -> None:
    service.start_error = locator.LocatorError(
        locator.ErrorCode.IOS_VERSION_UNSUPPORTED, "iOS 17 不支持"
    )
    response = client.post("/location", json={"lat": 1.0, "lon": 2.0})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == locator.ErrorCode.IOS_VERSION_UNSUPPORTED


def test_post_location_maps_missing_device(
    client: TestClient, service: FakeLocator
) -> None:
    service.start_error = locator.LocatorError(
        locator.ErrorCode.DEVICE_NOT_CONNECTED, "未连接设备"
    )
    response = client.post("/location", json={"lat": 1.0, "lon": 2.0})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == locator.ErrorCode.DEVICE_NOT_CONNECTED


def test_delete_location_clears(
    client: TestClient, service: FakeLocator
) -> None:
    response = client.delete("/location")
    assert response.status_code == 200
    assert response.json()["data"]["enabled"] is False
    assert service.stop_called is True
