"""Shared polling for Green Mountain Grill entities."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .gmg import grill as Grill

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=30)


class GmgCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls one grill's status packet for all of its entities."""

    def __init__(self, hass: HomeAssistant, grill: Grill) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=None,
            name=f"GMG {grill._serial_number}",
            update_interval=SCAN_INTERVAL,
        )
        self.grill = grill

    async def _async_update_data(self) -> dict[str, Any]:
        state = await self.hass.async_add_executor_job(self.grill.status)
        if not state:
            raise UpdateFailed(f"No response from grill {self.grill._serial_number} at {self.grill._ip}")
        return state

    async def async_command(self, func, *args) -> None:
        """Send a command to the grill, then refresh state."""
        try:
            await self.hass.async_add_executor_job(func, *args)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        await self.async_request_refresh()


class GmgEntity(CoordinatorEntity[GmgCoordinator]):
    """Base for entities that read the shared grill state."""

    def __init__(self, coordinator: GmgCoordinator) -> None:
        super().__init__(coordinator)
        self._grill = coordinator.grill
        self._serial = coordinator.grill._serial_number

    @property
    def _state(self) -> dict[str, Any] | None:
        return self.coordinator.data
