"""Green Mountain Grill climate platform.

One DataUpdateCoordinator per grill polls the status packet once per interval;
the grill entity and both probe entities read from that shared result. All
network I/O runs in the executor so Home Assistant's event loop never blocks.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.climate import (
    PLATFORM_SCHEMA as CLIMATE_PLATFORM_SCHEMA,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, CONF_HOST, UnitOfTemperature
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.discovery import async_load_platform
from homeassistant.helpers.start import async_at_started

from .const import DOMAIN
from .coordinator import GmgCoordinator, GmgEntity
from .gmg import createGrillObject, grill as Grill, grills

_LOGGER = logging.getLogger(__name__)

CONF_GRILL_NAME = "grill_name"
DEFAULT_NAME = "GMGGrill"
PROBE_COUNT = 2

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
    coordinators = hass.data.setdefault(DOMAIN, {})
    serials: list[str] = []
    for my_grill in all_grills:
        _LOGGER.debug(f"Found grill IP: {my_grill._ip} Serial: {my_grill._serial_number}")
        coordinator = GmgCoordinator(hass, my_grill)
        # Don't fail setup if the grill is off; entities show unavailable until it answers.
        await coordinator.async_refresh()
        coordinators[my_grill._serial_number] = coordinator
        serials.append(my_grill._serial_number)

        entities.append(GmgGrill(coordinator))
        for probe in range(1, PROBE_COUNT + 1):
            entities.append(GmgGrillProbe(coordinator, probe))

    async_add_entities(entities)

    if serials:
        # Fire state, mode, warning and low-pellet entities share the same coordinator.
        # Load them once HA has started so the sensor components are set up from YAML first.
        @callback
        def _load_platforms(hass: HomeAssistant) -> None:
            for platform in (Platform.SENSOR, Platform.BINARY_SENSOR):
                hass.async_create_task(
                    async_load_platform(hass, platform, DOMAIN, {"serials": serials}, {})
                )

        async_at_started(hass, _load_platforms)


class GmgClimateEntity(GmgEntity, ClimateEntity):
    """Common base: temperatures are reported in Fahrenheit; HA converts them."""

    _attr_native_temperature_unit = UnitOfTemperature.FAHRENHEIT
    _attr_target_temperature_step = 1
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE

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
    def hvac_action(self) -> HVACAction | None:
        power = self._power
        if power is None:
            return None
        if power == Grill.POWER_ON:
            return HVACAction.HEATING
        if power in (Grill.POWER_FAN, Grill.POWER_COLD_SMOKE):
            return HVACAction.FAN
        return HVACAction.OFF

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
            "mode": Grill.POWER_STATES.get(self._state.get("on"), "other"),
            "fire_state": self._state.get("fireState"),
            "fire_state_percentage": self._state.get("fireStatePercentage"),
            "warn_state": self._state.get("warnState"),
            "warn_code": self._state.get("warnCode"),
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
