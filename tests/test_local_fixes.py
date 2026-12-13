"""Tests for the local fixes: shared polling, probe handling, native temperature API."""

from pathlib import Path
import logging
from unittest.mock import Mock

import pytest
from homeassistant import config_entries, loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.gmg.gmg import grill as Grill

# Real status packet from a Daniel Boone (firmware DB02SUF02.3): grill off,
# 53 F, set temp 150 F, both probes unplugged.
REAL_PACKET = [85, 82, 53, 0, 89, 2, 150, 0, 6, 11, 20, 50, 25, 25, 25, 25, 89, 2, 0, 0,
               255, 255, 255, 255, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 3, 0, 0, 0, 0, 0,
               68, 66, 48, 50, 83, 85, 70, 48, 50, 46, 51]


def parsed(packet):
    return Grill("192.0.2.1", "GMG1").gmg_status_response(list(packet))


def test_decode_helpers():
    assert Grill.decode_temp(44, 1) == 300
    assert Grill.decode_temp(225, 0) == 225
    assert Grill.decode_probe_temp(89, 2) is None   # unplugged sentinel (601)
    assert Grill.decode_probe_temp(1, 1) == 257
    assert Grill.decode_probe_temp(89, 0) == 89     # a real 89 F reading is kept


def test_set_temp_probe_rejects_unknown_probe():
    with pytest.raises(ValueError):
        Grill("192.0.2.1").set_temp_probe(150, 3)


async def setup_hass(tmp_path, monkeypatch, status):
    components = tmp_path / "custom_components"
    components.mkdir()
    (components / "gmg").symlink_to(
        Path(__file__).resolve().parents[1] / "custom_components" / "gmg", target_is_directory=True
    )
    hass = HomeAssistant(str(tmp_path))
    hass.config.units = US_CUSTOMARY_SYSTEM
    device = Mock(_ip="192.0.2.1", _serial_number="GMG00000001")
    device.status = status
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await async_load_base_functionality(hass)
    await loader.async_get_integration(hass, "gmg")
    monkeypatch.setattr("custom_components.gmg.climate.createGrillObject", lambda *_: [device])
    assert await async_setup_component(
        hass, "climate",
        {"climate": [{"platform": "gmg", "host": "192.0.2.1", "grill_name": "GMG00000001"}]},
    )
    await hass.async_block_till_done()
    return hass, device


@pytest.mark.asyncio
async def test_real_packet_one_poll_and_unplugged_probes(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    status = Mock(return_value=parsed(REAL_PACKET))
    hass, device = await setup_hass(tmp_path, monkeypatch, status)
    try:
        assert status.call_count == 1  # one poll shared by all three entities
        g = hass.states.get("climate.gmg00000001")
        assert g.state == "off"
        assert g.attributes["current_temperature"] == 53
        assert g.attributes["temperature"] == 150
        assert g.attributes["fire_state"] == 1
        for n in (1, 2):
            p = hass.states.get(f"climate.gmg00000001_probe_{n}")
            assert p.state == "off"
            assert p.attributes["current_temperature"] is None
            assert p.attributes["plugged_in"] is False
        assert "deprecated" not in caplog.text
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_cooking_probe2_and_high_byte(tmp_path, monkeypatch):
    packet = list(REAL_PACKET)
    packet[30] = 1                 # on
    packet[2], packet[3] = 44, 1   # grill 300 F
    packet[6], packet[7] = 69, 1   # set 325 F
    packet[4], packet[5] = 89, 2   # probe 1 unplugged
    packet[16], packet[17] = 140, 0  # probe 2 at 140 F
    packet[18], packet[19] = 165, 0  # probe 2 target 165
    packet[28], packet[29] = 165, 0  # probe 1 target also 165 (old code skipped probe 2 here)
    status = Mock(return_value=parsed(packet))
    hass, device = await setup_hass(tmp_path, monkeypatch, status)
    try:
        g = hass.states.get("climate.gmg00000001")
        assert g.state == "heat"
        assert g.attributes["current_temperature"] == 300
        assert g.attributes["temperature"] == 325
        p2 = hass.states.get("climate.gmg00000001_probe_2")
        assert p2.state == "heat"
        assert p2.attributes["current_temperature"] == 140
        assert hass.states.get("climate.gmg00000001_probe_1").state == "off"

        await hass.services.async_call(
            "climate", "set_temperature",
            {"entity_id": "climate.gmg00000001_probe_2", "temperature": 160}, blocking=True)
        device.set_temp_probe.assert_called_once_with(160, 2)

        await hass.services.async_call(
            "climate", "set_temperature",
            {"entity_id": "climate.gmg00000001", "temperature": 275}, blocking=True)
        device.set_temp.assert_called_once_with(275)
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_grill_offline_at_boot(tmp_path, monkeypatch):
    status = Mock(return_value=None)
    hass, device = await setup_hass(tmp_path, monkeypatch, status)
    try:
        for eid in ("climate.gmg00000001", "climate.gmg00000001_probe_1", "climate.gmg00000001_probe_2"):
            assert hass.states.get(eid).state == "unavailable"
        # Grill comes online; next refresh brings entities back
        status.return_value = parsed(REAL_PACKET)
        assert await async_setup_component(hass, "homeassistant", {})
        await hass.services.async_call(
            "homeassistant", "update_entity", {"entity_id": "climate.gmg00000001"}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get("climate.gmg00000001").state == "off"
        assert hass.states.get("climate.gmg00000001_probe_1").state == "off"
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_set_temp_refused_when_off(tmp_path, monkeypatch):
    status = Mock(return_value=parsed(REAL_PACKET))
    hass, device = await setup_hass(tmp_path, monkeypatch, status)
    try:
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                "climate", "set_temperature",
                {"entity_id": "climate.gmg00000001_probe_1", "temperature": 160}, blocking=True)
        device.set_temp_probe.assert_not_called()
    finally:
        await hass.async_stop()
