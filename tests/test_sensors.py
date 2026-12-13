"""Tests for fire state, mode, warning and low-pellet entities, and cold smoke."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from homeassistant import config_entries, loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.gmg.gmg import grill as Grill

# Real idle packet from a Daniel Boone (firmware DB02SUF02.3)
IDLE = [85, 82, 53, 0, 89, 2, 150, 0, 6, 11, 20, 50, 25, 25, 25, 25, 89, 2, 0, 0,
        255, 255, 255, 255, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 3, 0, 0, 0, 0, 0,
        68, 66, 48, 50, 83, 85, 70, 48, 50, 46, 51]
S = "gmg00000001"


def packet(**changes):
    p = list(IDLE)
    for index, value in changes.items():
        p[int(index[1:])] = value
    return Grill("192.0.2.1", "GMG00000001").gmg_status_response(p)


async def start(tmp_path, monkeypatch, state):
    components = tmp_path / "custom_components"
    components.mkdir()
    (components / "gmg").symlink_to(
        Path(__file__).resolve().parents[1] / "custom_components" / "gmg", target_is_directory=True)
    hass = HomeAssistant(str(tmp_path))
    hass.config.units = US_CUSTOMARY_SYSTEM
    device = Mock(_ip="192.0.2.1", _serial_number="GMG00000001")
    device.status = Mock(return_value=state)
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await async_load_base_functionality(hass)
    await loader.async_get_integration(hass, "gmg")
    monkeypatch.setattr("custom_components.gmg.climate.createGrillObject", lambda *_: [device])
    assert await async_setup_component(
        hass, "climate", {"climate": [{"platform": "gmg", "host": "192.0.2.1", "grill_name": "GMG00000001"}]})
    await hass.async_block_till_done()
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    return hass, device


def st(hass, eid):
    s = hass.states.get(eid)
    assert s is not None, eid
    return s


@pytest.mark.asyncio
async def test_idle_grill(tmp_path, monkeypatch):
    hass, device = await start(tmp_path, monkeypatch, packet())
    try:
        assert st(hass, f"sensor.{S}_fire_state").state == "off"
        assert st(hass, f"sensor.{S}_mode").state == "off"
        assert st(hass, f"sensor.{S}_warning").state == "none"
        assert st(hass, f"binary_sensor.{S}_low_pellets").state == "off"
        assert st(hass, f"climate.{S}").attributes["hvac_action"] == "off"
        assert device.status.call_count == 1  # sensors reuse the climate poll
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_low_pellets(tmp_path, monkeypatch):
    hass, _ = await start(tmp_path, monkeypatch, packet(b30=1, b32=3, b24=128))
    try:
        assert st(hass, f"binary_sensor.{S}_low_pellets").state == "on"
        assert st(hass, f"sensor.{S}_warning").state == "low_pellets"
        assert st(hass, f"sensor.{S}_fire_state").state == "running"
        assert st(hass, f"climate.{S}").attributes["hvac_action"] == "heating"
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_cold_smoke(tmp_path, monkeypatch):
    hass, device = await start(tmp_path, monkeypatch, packet(b30=3, b32=198))
    try:
        climate = st(hass, f"climate.{S}")
        assert climate.state == "fan_only"
        assert climate.attributes["hvac_action"] == "fan"
        assert climate.attributes["mode"] == "cold_smoke"
        assert st(hass, f"sensor.{S}_mode").state == "cold_smoke"
        assert st(hass, f"sensor.{S}_fire_state").state == "cold_smoke"
        await hass.services.async_call(
            "climate", "set_hvac_mode", {"entity_id": f"climate.{S}", "hvac_mode": "fan_only"}, blocking=True)
        device.power_on_cool.assert_called_once_with()
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_cooldown_and_unknown_warning(tmp_path, monkeypatch):
    hass, _ = await start(tmp_path, monkeypatch, packet(b30=2, b32=4, b24=7))
    try:
        assert st(hass, f"sensor.{S}_mode").state == "fan_cooldown"
        assert st(hass, f"sensor.{S}_fire_state").state == "cool_down"
        warning = st(hass, f"sensor.{S}_warning")
        assert warning.state == "other"
        assert warning.attributes["raw_value"] == 7
        assert st(hass, f"binary_sensor.{S}_low_pellets").state == "off"
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_grill_offline(tmp_path, monkeypatch):
    hass, _ = await start(tmp_path, monkeypatch, None)
    try:
        for eid in (f"sensor.{S}_fire_state", f"sensor.{S}_warning", f"binary_sensor.{S}_low_pellets"):
            assert st(hass, eid).state == "unavailable"
    finally:
        await hass.async_stop()
