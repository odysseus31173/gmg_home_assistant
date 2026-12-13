"""Green Mountain Grill low-pellet alarm."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import GmgCoordinator, GmgEntity
from .gmg import grill as Grill


async def async_setup_platform(hass: HomeAssistant, config, async_add_entities, discovery_info=None):
    """Set up binary sensors for grills found by the climate platform."""
    if not discovery_info:
        return
    coordinators: dict[str, GmgCoordinator] = hass.data.get(DOMAIN, {})
    async_add_entities(GmgLowPellets(coordinators[serial]) for serial in discovery_info["serials"])


class GmgLowPellets(GmgEntity, BinarySensorEntity):
    """On when the grill reports its low-pellet warning."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:barrel"

    def __init__(self, coordinator: GmgCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{self._serial}_low_pellets"
        self._attr_name = f"{self._serial} Low pellets"

    @property
    def is_on(self) -> bool | None:
        if not self._state:
            return None
        return self._state.get("warnCode") == Grill.WARN_LOW_PELLETS

    @property
    def extra_state_attributes(self):
        return {"warn_code": self._state.get("warnCode")} if self._state else {}
