"""#265 reads the phone's location on Android (flet-geolocator) and sends it to the hub for local web searches"""
import asyncio
import time
from typing import Optional

import flet as ft

from rueckgrat_client.common import get_logger
from rueckgrat_client.utils import Hub
logger = get_logger()

try:  # only bundled into the Android build (see pyproject.toml), absent on desktop
    import flet_geolocator as fg
except ImportError:
    fg = None


class AndroidLocation:
    """attaches flet-geolocator on Android, updates the hub's device_location when logged in and permission is granted.
    absent / no-op on desktop; failures never block the app"""

    MIN_REFRESH_SECONDS = 15 * 60

    _page: Optional[ft.Page] = None
    _service = None
    _asked: bool = False
    _last_sent: float = 0.0
    _lock: Optional[asyncio.Lock] = None

    @classmethod
    def attach(cls, page: ft.Page):
        cls._page = page
        cls._service = None
        cls._asked = False
        cls._last_sent = 0.0
        cls._lock = None
        Hub.register_session_change(cls._on_session)
        if fg is not None and getattr(page, "platform", None) == ft.PagePlatform.ANDROID:
            cls._service = fg.Geolocator()
            page.services.append(cls._service)
            page.update()

    @classmethod
    def is_available(cls) -> bool:
        return cls._service is not None

    @classmethod
    def _on_session(cls, logged_in: bool):
        if logged_in and cls._page is not None and cls.is_available():
            cls._page.run_task(cls._refresh_background)

    @classmethod
    async def _refresh_background(cls):
        try:
            await cls.refresh(ask_permission=True, force=False)
        except Exception as e:
            logger.debug(f"background android location refresh failed: {repr(e)}")

    @classmethod
    def _granted(cls, status) -> bool:
        if fg is None or status is None:
            return False
        return status in (fg.GeolocatorPermissionStatus.WHILE_IN_USE, fg.GeolocatorPermissionStatus.ALWAYS)

    @classmethod
    async def refresh(cls, ask_permission: bool = False, force: bool = False) -> tuple[str, Optional[str]]:
        """reads the phone's position and sends it to the hub. returns (resolved_location, error_or_None)"""
        if not cls.is_available():
            return "", "Phone location is only available on Android"
        if not force and cls._last_sent and (time.monotonic() - cls._last_sent) < cls.MIN_REFRESH_SECONDS:
            return "", None

        if cls._lock is None:
            cls._lock = asyncio.Lock()
        async with cls._lock:
            if not force and cls._last_sent and (time.monotonic() - cls._last_sent) < cls.MIN_REFRESH_SECONDS:
                return "", None
            try:
                enabled = await cls._service.is_location_service_enabled()
            except Exception as e:
                logger.debug(f"is_location_service_enabled failed: {repr(e)}")
                return "", "Could not check phone location services"
            if not enabled:
                return "", "Location services are turned off on this phone"

            try:
                status = await cls._service.get_permission_status()
            except Exception as e:
                logger.debug(f"get_permission_status failed: {repr(e)}")
                return "", "Could not check location permission"

            if not cls._granted(status):
                can_ask = fg is not None and status == fg.GeolocatorPermissionStatus.DENIED
                if can_ask and (ask_permission or not cls._asked):
                    cls._asked = True
                    try:
                        status = await cls._service.request_permission()
                    except Exception as e:
                        logger.debug(f"request_permission failed: {repr(e)}")
                        return "", "Could not request location permission"

            if not cls._granted(status):
                return "", "Location permission was not granted"

            position = None
            if not force:
                try:
                    position = await cls._service.get_last_known_position()
                except Exception as e:
                    logger.debug(f"get_last_known_position failed: {repr(e)}")
            if position is None:
                try:
                    config = fg.GeolocatorConfiguration(accuracy=fg.GeolocatorPositionAccuracy.LOW)
                    position = await cls._service.get_current_position(configuration=config)
                except Exception as e:
                    logger.debug(f"get_current_position failed: {repr(e)}")
                    return "", "Could not read the phone's location"

            if position is None or position.latitude is None or position.longitude is None:
                return "", "Phone location is not available right now"

            location, error = await asyncio.to_thread(Hub.set_device_location, position.latitude, position.longitude)
            if not error:
                cls._last_sent = time.monotonic()
            return location, error
