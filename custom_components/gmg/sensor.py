"""Green Mountain Grill status sensors: fire state, mode and warning."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import GmgCoordinator, GmgEntity
from .gmg import grill as Grill


async def async_setup_platform(hass: HomeAssistant, config, async_add_entities, discovery_info=None):
    """Set up sensors for grills found by the climate platform."""
    if not discovery_info:
        return
    coordinators: dict[str, GmgCoordinator] = hass.data.get(DOMAIN, {})
    entities: list[SensorEntity] = []
    for serial in discovery_info["serials"]:
        coordinator = coordinators[serial]
        entities += [
            GmgEnumSensor(coordinator, "fire_state", "Fire state", "mdi:fire", "fireState", Grill.FIRE_STATES),
            GmgEnumSensor(coordinator, "mode", "Mode", "mdi:grill", "on", Grill.POWER_STATES),
            GmgEnumSensor(coordinator, "warning", "Warning", "mdi:alert", "warnCode", Grill.WARN_CODES),
        ]
    async_add_entities(entities)


class GmgEnumSensor(GmgEntity, SensorEntity):
    """A grill status value shown as a named state."""

    _attr_device_class = SensorDeviceClass.ENUM

    def __init__(self, coordinator, key, label, icon, field, names: dict[int, str]) -> None:
        super().__init__(coordinator)
        self._field = field
        self._names = names
        self._attr_unique_id = f"{self._serial}_{key}"
        self._attr_name = f"{self._serial} {label}"
        self._attr_icon = icon
        # "other" covers values the community decoding doesn't know yet.
        self._attr_options = list(dict.fromkeys([*names.values(), "other"]))

    @property
    def native_value(self) -> str | None:
        if not self._state:
            return None
        raw = self._state.get(self._field)
        if raw is None:
            return None
        return self._names.get(raw, "other")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"raw_value": self._state.get(self._field)} if self._state else {}
