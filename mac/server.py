"""FastAPI companion server for the VirtualLocation iOS app.

Every endpoint returns the same envelope::

    {"ok": true, "data": {...}, "error": null}
    {"ok": false, "data": null, "error": {"code": "...", "message": "..."}}

Successful responses use 2xx; coded business failures use a meaningful HTTP
status AND the same envelope, so the iOS client can classify errors reliably.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

try:
    from .config import Config
    from .locator import (
        ErrorCode,
        Locator,
        LocatorError,
        LocationTarget,
        validate_coordinates,
    )
except ImportError:  # pragma: no cover - depends on invocation style
    from config import Config  # type: ignore[no-redef]
    from locator import (  # type: ignore[no-redef]
        ErrorCode,
        Locator,
        LocatorError,
        LocationTarget,
        validate_coordinates,
    )


LOGGER = logging.getLogger("virtualocation.server")

_STATUS_CODE_BY_ERROR: Dict[str, int] = {
    ErrorCode.INVALID_COORDINATES: 400,
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.DEVICE_NOT_CONNECTED: 409,
    ErrorCode.DEVICE_NOT_FOUND: 409,
    ErrorCode.DEVICE_LIST_FAILED: 409,
    ErrorCode.IOS_VERSION_UNSUPPORTED: 422,
    ErrorCode.PYMOBILEDEVICE3_MISSING: 503,
    ErrorCode.COMMAND_TIMEOUT: 504,
}


class LocationRequest(BaseModel):
    """Request body for ``POST /location``."""

    lat: float
    lon: float
    name: str = Field(default="", max_length=120)


def _envelope(
    data: Optional[Dict[str, Any]] = None,
    error: Optional[Dict[str, str]] = None,
    status_code: int = 200,
) -> JSONResponse:
    """Create a JSON response using the shared response envelope."""
    return JSONResponse(
        status_code=status_code,
        content={
            "ok": error is None,
            "data": data,
            "error": error,
        },
    )


def _error_response(code: str, message: str) -> JSONResponse:
    """Create a coded error response with an appropriate HTTP status."""
    return _envelope(
        data=None,
        error={"code": code, "message": message},
        status_code=_STATUS_CODE_BY_ERROR.get(code, 500),
    )


def create_app(locator: Optional[Locator] = None) -> FastAPI:
    """Build the FastAPI application.

    Args:
        locator: Optional locator instance, mainly used by tests.

    Returns:
        A configured FastAPI application.
    """
    config = Config.from_env()
    service = locator if locator is not None else Locator(config)

    app = FastAPI(
        title="VirtualLocation Mac Service",
        version="1.0.0",
        description="LAN service that injects a simulated iOS location via pymobiledevice3.",
    )
    app.state.locator = service
    app.state.config = config

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(LocatorError)
    async def handle_locator_error(_request: Request, exc: LocatorError) -> JSONResponse:
        """Translate coded locator failures into the shared envelope."""
        LOGGER.warning("Locator error: %s - %s", exc.code, exc.message)
        return _error_response(exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Translate pydantic validation failures into the shared envelope."""
        first = exc.errors()[0] if exc.errors() else {}
        location = ".".join(str(part) for part in first.get("loc", ()))
        message = f"请求参数无效：{location} {first.get('msg', '')}".strip()
        return _error_response(ErrorCode.INVALID_REQUEST, message)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        """Prevent stack traces from leaking through the LAN API."""
        LOGGER.exception("Unexpected server error", exc_info=exc)
        return _error_response(ErrorCode.INTERNAL_ERROR, f"服务内部错误：{exc}")

    @app.get("/health")
    async def health() -> JSONResponse:
        """Report service health, pymobiledevice3 availability and device count."""
        return _envelope(data=service.health())

    @app.get("/devices")
    async def devices() -> JSONResponse:
        """List USB-connected iOS devices."""
        items = [device.to_dict() for device in service.list_devices()]
        return _envelope(
            data={
                "devices": items,
                "selected_udid": config.device_udid or None,
            }
        )

    @app.get("/status")
    async def status() -> JSONResponse:
        """Report the authoritative injection state."""
        snapshot = service.status().to_dict()
        snapshot["server_time"] = datetime.now(timezone.utc).isoformat()
        return _envelope(data=snapshot)

    @app.post("/location")
    async def set_location(request: LocationRequest) -> JSONResponse:
        """Start or replace the simulated location."""
        lat, lon = validate_coordinates(request.lat, request.lon)
        target = LocationTarget(latitude=lat, longitude=lon, name=request.name.strip())
        snapshot = service.start(target).to_dict()
        LOGGER.info("Location injection started: %s, %s", lat, lon)
        return _envelope(data=snapshot)

    @app.delete("/location")
    async def clear_location() -> JSONResponse:
        """Stop the injection process and clear the simulated location."""
        snapshot = service.stop()
        data: Dict[str, Any] = {
            "enabled": False,
            "message": "虚拟定位已关闭。",
        }
        if snapshot.error:
            data["warning"] = snapshot.error
        LOGGER.info("Location injection stopped")
        return _envelope(data=data)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    runtime_config = Config.from_env()
    logging.basicConfig(level=runtime_config.log_level)
    uvicorn.run(
        app,
        host=runtime_config.host,
        port=runtime_config.port,
        log_level=runtime_config.log_level.lower(),
    )
