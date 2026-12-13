"""Green Mountain Grill climate platform.

One DataUpdateCoordinator per grill polls the status packet once per interval;
the grill entity and both probe entities read from that shared result. All
network I/O runs in the executor so Home Assistant's event loop never blocks.
"""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.climate import (
    PLATFORM_SCHEMA as CLIMATE_PLATFORM_SCHEMA,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, CONF_HOST, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .gmg import createGrillObject, grill as Grill, grills

_LOGGER = logging.getLogger(__name__)

CONF_GRILL_NAME = "grill_name"
DEFAULT_NAME = "GMGGrill"
PROBE_COUNT = 2

SCAN_INTERVAL = timedelta(seconds=30)

# The GMG manual says to wait until the grill reaches 150 F before changing the
# set temperature. A little slack keeps a grill hovering near 150 usable.
MIN_TEMP_TO_CHANGE_SETPOINT = 140

PLATFORM_SCHEMA = CLIMATE_PLATFORM_SCHEMA.extend(
    {
        vol.Optional(CONF_HOST): cv.string,
        vol.Optional(CONF_GRILL_NAME, default=DEFAULT_NAME): cv.string,
    }
)


async def async_setup_platform(hass: HomeAssistant, config, async_add_entities, discovery_info=None):
    """Set up GMG grills from YAML."""
    _LOGGER.debug("Looking for grills")

    host_ip = config.get(CONF_HOST)
    host_name = config.get(CONF_GRILL_NAME)
    _LOGGER.debug(f"hostIP from config file: {host_ip}")

    if host_ip is None:
        _LOGGER.debug("No grills configured in yml, autodiscovering grills.")
        all_grills = await hass.async_add_executor_job(grills, 2)
        if not all_grills:
            _LOGGER.warning(
                "No Green Mountain Grill found by autodiscovery. Make sure the grill is on "
                "and on the same network, or set 'host' in configuration.yaml."
            )
    else:
        _LOGGER.debug(f"Grill found in configuration file. {host_ip},{host_name}")
        all_grills = createGrillObject(host_ip, host_name)

    entities: list[ClimateEntity] = []
    for my_grill in all_grills:
        _LOGGER.debug(f"Found grill IP: {my_grill._ip} Serial: {my_grill._serial_number}")
        coordinator = GmgCoordinator(hass, my_grill)
        # Don't fail setup if the grill is off; entities show unavailable until it answers.
        await coordinator.async_refresh()

        entities.append(GmgGrill(coordinator))
        for probe in range(1, PROBE_COUNT + 1):
            entities.append(GmgGrillProbe(coordinator, probe))

    async_add_entities(entities)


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


class GmgClimateEntity(CoordinatorEntity[GmgCoordinator], ClimateEntity):
    """Common base: temperatures are reported in Fahrenheit; HA converts them."""

    _attr_native_temperature_unit = UnitOfTemperature.FAHRENHEIT
    _attr_target_temperature_step = 1
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE

    def __init__(self, coordinator: GmgCoordinator) -> None:
        super().__init__(coordinator)
        self._grill = coordinator.grill

    @property
    def _state(self) -> dict[str, Any] | None:
        return self.coordinator.data

    @property
    def _power(self) -> int | None:
        return self._state.get("on") if self._state else None


class GmgGrill(GmgClimateEntity):
    """The grill itself."""

    _attr_icon = "mdi:grill"
    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.FAN_ONLY, HVACMode.OFF]
    _attr_min_temp = Grill.MIN_TEMP_F
    _attr_max_temp = Grill.MAX_TEMP_F

    def __init__(self, coordinator: GmgCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{self._grill._serial_number}"
        self._attr_name = self._attr_unique_id

    @property
    def hvac_mode(self) -> HVACMode:
        power = self._power
        if power == Grill.POWER_ON:
            return HVACMode.HEAT
        if power in (Grill.POWER_FAN, Grill.POWER_COLD_SMOKE):
            return HVACMode.FAN_ONLY
        return HVACMode.OFF

    @property
    def native_current_temperature(self) -> float | None:
        if not self._state:
            return None
        return Grill.decode_temp(self._state.get("temp"), self._state.get("temp_high"))

    @property
    def native_target_temperature(self) -> float | None:
        if not self._state:
            return None
        return Grill.decode_temp(self._state.get("grill_set_temp"), self._state.get("grill_set_temp_high"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if not self._state:
            return {}
        return {
            "power_state": self._state.get("on"),
            "fire_state": self._state.get("fireState"),
            "fire_state_percentage": self._state.get("fireStatePercentage"),
            "warn_state": self._state.get("warnState"),
            "ip_address": self._grill._ip,
        }

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None:
            return
        temperature = int(round(temperature))
        if temperature == self.native_target_temperature:
            return
        if self.hvac_mode == HVACMode.OFF:
            raise HomeAssistantError("Grill is off; turn it on before setting a temperature")
        current = self.native_current_temperature
        if current is None or current < MIN_TEMP_TO_CHANGE_SETPOINT:
            raise HomeAssistantError(
                f"Grill is at {current}°F; wait until it reaches 150°F before changing the temperature"
            )
        _LOGGER.debug(f"Setting temperature to {temperature}")
        await self.coordinator.async_command(self._grill.set_temp, temperature)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.HEAT:
            func = self._grill.power_on
        elif hvac_mode == HVACMode.OFF:
            func = self._grill.power_off
        elif hvac_mode == HVACMode.FAN_ONLY:
            func = self._grill.power_on_cool
        else:
            raise HomeAssistantError(f"Unsupported hvac mode: {hvac_mode}")
        await self.coordinator.async_command(func)


class GmgGrillProbe(GmgClimateEntity):
    """One of the grill's food probes."""

    _attr_icon = "mdi:thermometer-lines"
    # HEAT is listed so the reported mode is valid; the probe's mode follows the grill.
    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.OFF]
    _attr_min_temp = Grill.MIN_TEMP_F_PROBE
    _attr_max_temp = Grill.MAX_TEMP_F_PROBE

    def __init__(self, coordinator: GmgCoordinator, probe_number: int) -> None:
        super().__init__(coordinator)
        self._probe_number = probe_number
        self._attr_unique_id = f"{self._grill._serial_number}_probe_{probe_number}"
        self._attr_name = self._attr_unique_id

    @property
    def plugged_in(self) -> bool:
        return self.native_current_temperature is not None

    @property
    def hvac_mode(self) -> HVACMode:
        if self._power == Grill.POWER_ON and self.plugged_in:
            return HVACMode.HEAT
        return HVACMode.OFF

    @property
    def native_current_temperature(self) -> float | None:
        if not self._state:
            return None
        n = self._probe_number
        return Grill.decode_probe_temp(self._state.get(f"probe{n}_temp"), self._state.get(f"probe{n}_temp_high"))

    @property
    def native_target_temperature(self) -> float | None:
        if not self._state:
            return None
        n = self._probe_number
        target = Grill.decode_temp(self._state.get(f"probe{n}_set_temp"), self._state.get(f"probe{n}_set_temp_high"))
        # 0 means no probe target is set (the lowest valid target is 32 F)
        return target or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"plugged_in": self.plugged_in} if self._state else {}

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None:
            return
        temperature = int(round(temperature))
        if temperature == self.native_target_temperature:
            return
        if not self._power:
            raise HomeAssistantError("Grill is off; turn it on before setting a probe temperature")
        _LOGGER.debug(f"Setting probe {self._probe_number} temperature to {temperature}")
        await self.coordinator.async_command(self._grill.set_temp_probe, temperature, self._probe_number)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        raise HomeAssistantError("A probe's mode follows the grill; change the grill's mode instead")
