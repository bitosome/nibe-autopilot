"""Temporary conditions pause control; only proven failures latch it off."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.nibe_autopilot import const

from .test_runtime import enable, unacknowledged

FREQUENCY = "frequency_limit_entity"
HEATER = "heater_limit_entity"


def report(hass, entity_id, value, *, at=None):
    """Report a state now, or as if it had been reported at another time."""
    state = hass.states.get(entity_id)
    hass.states.async_set(
        entity_id,
        str(value),
        state.attributes,
        force_update=True,
        timestamp=at.timestamp() if at else None,
    )


def make_mode_stale(hass, c):
    report(hass, c.config["mode_entity"], "AUTO", at=dt_util.utcnow() - timedelta(seconds=301))


def make_mode_unavailable(hass, c):
    report(hass, c.config["mode_entity"], "unavailable")


def interrupt_storage(c, action):
    """Run an action during the persistence await directly before a pump write."""
    original = c.persist

    async def persist():
        await original()
        if c.memory.last_add >= persist.armed:
            action()

    persist.armed = dt_util.utcnow().timestamp()
    c.persist = persist
    return original


async def heater_increase_due(hass, c):
    """Make the next cycle want one heater increase, which records a cooldown."""
    now = dt_util.utcnow().timestamp()
    c.pending.clear()
    c.write_timeouts.clear()
    c.memory.last_add = now - 1200
    c.transient.heater_idle_since = now - 600
    report(hass, c.config[HEATER], 0)
    return now - 1200


@pytest.mark.parametrize("interrupt", [make_mode_stale, make_mode_unavailable])
async def test_mode_loss_during_a_cycle_pauses_and_resumes(hass, installed, interrupt):
    entry, calls = installed
    c = entry.runtime_data
    await enable(hass, entry)
    async with c.lock:
        cooldown = await heater_increase_due(hass, c)
        original = interrupt_storage(c, lambda: interrupt(hass, c))
        calls.clear()
    await c.async_refresh()
    c.persist = original
    assert c.enabled and c.error == ""
    assert c.data["status"] == "blocked"
    assert c.data["interlock"] in ("operating_mode_stale", "pump_not_confirmed_auto")
    assert calls == []
    # Nothing was sent, so the unsent increase must not consume its cooldown.
    assert c.memory.last_add == cooldown
    report(hass, c.config["mode_entity"], "AUTO")
    await c.async_refresh()
    assert c.enabled and c.data["status"] == "active" and c.data["interlock"] is None
    assert {"entity_id": c.config[HEATER], "value": 3} in calls


async def test_mode_expiring_between_two_writes_pauses(hass, installed):
    """Production incident: the mode reading aged out while another write was in flight."""
    entry, calls = installed
    c = entry.runtime_data
    await enable(hass, entry)
    original = c.operating_error
    results = iter([None])  # fresh at the start of the cycle, stale at the first write
    async with c.lock:
        await heater_increase_due(hass, c)
        calls.clear()
        c.operating_error = lambda: next(results, "operating_mode_stale")
    await c.async_refresh()
    assert c.enabled and c.error == "" and calls == []
    assert c.data["status"] == "blocked" and c.data["interlock"] == "operating_mode_stale"
    c.operating_error = original
    await c.async_refresh()
    assert c.enabled and c.data["status"] == "active"


async def test_reload_during_a_write_does_not_leave_control_off(hass, installed):
    entry, calls = installed
    c = entry.runtime_data
    await enable(hass, entry)
    async with c.lock:
        await heater_increase_due(hass, c)
        calls.clear()
        original = interrupt_storage(c, lambda: setattr(c, "closing", True))
    await c.async_refresh()
    c.persist = original
    assert c.enabled and c.error == "" and calls == []
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data is not c and entry.runtime_data.enabled


async def test_shutdown_is_not_reported_as_a_controller_failure(hass, installed):
    entry, _ = installed
    c = entry.runtime_data
    await enable(hass, entry)
    hass.set_state(CoreState.stopping)
    try:
        c.memory.recovery_until += 1  # anything that would need saving
        await c.async_refresh()
        assert c.enabled and c.error == "" and not c.storage_error
    finally:
        hass.set_state(CoreState.running)


async def test_write_lost_in_an_outage_is_sent_again_after_recovery(hass, installed):
    entry, calls = installed
    c = entry.runtime_data
    await enable(hass, entry)
    now = dt_util.utcnow()
    async with c.lock:
        report(hass, c.config["priority_entity"], "HEAT")
        report(hass, c.config[FREQUENCY], "85")
        c.pending[FREQUENCY] = (50, now.timestamp() - 1)
        c.write_timeouts[FREQUENCY] = 2
        make_mode_stale(hass, c)
        calls.clear()
    await c.async_refresh()
    assert c.enabled and calls == []
    report(hass, c.config["mode_entity"], "AUTO")
    report(hass, c.config[FREQUENCY], "85")
    await c.async_refresh()
    assert c.enabled and c.error == ""
    assert {"entity_id": c.config[FREQUENCY], "value": 50} in calls


@pytest.mark.parametrize("value", ["85", "unavailable"])
async def test_only_a_readback_after_the_deadline_proves_a_lost_write(hass, installed, value):
    entry, calls = installed
    c = entry.runtime_data
    await enable(hass, entry)
    now = dt_util.utcnow()
    async with c.lock:
        report(hass, c.config["priority_entity"], "HEAT")
        report(hass, c.config[FREQUENCY], value, at=now - timedelta(seconds=60))
        c.pending[FREQUENCY] = (50, now.timestamp() - 1)
    await c.async_refresh()
    assert c.enabled and c.error == "" and FREQUENCY in c.pending
    report(hass, c.config[FREQUENCY], "85")
    await c.async_refresh()
    assert not c.enabled
    assert c.error == "write_failed: Pump write was not confirmed within five minutes"


async def test_control_can_be_enabled_again_after_an_unconfirmed_write(hass, installed):
    entry, calls = installed
    c = entry.runtime_data
    await enable(hass, entry)
    async with c.lock:
        report(hass, c.config["priority_entity"], "HEAT")
        c.pending[FREQUENCY] = (50, dt_util.utcnow().timestamp() - 1)
        report(hass, c.config[FREQUENCY], "85")
    await c.async_refresh()
    assert not c.enabled
    await c.async_set_enabled(True)
    assert c.enabled and c.error == "" and c.data["status"] == "active"


async def test_second_resend_waits_two_minutes(hass, installed, monkeypatch):
    entry, calls = installed
    await enable(hass, entry)
    c = entry.runtime_data
    monkeypatch.setattr(type(hass.services), "async_call", unacknowledged(hass, calls, apply=False))
    async with c.lock:
        calls.clear()
        c.pending.clear()
        report(hass, c.config["priority_entity"], "HEAT")
        report(hass, c.config[FREQUENCY], "85")
        for _ in range(4):
            await c._write(FREQUENCY, 50)
        assert len(calls) == 2
        deadline = dt_util.utcnow().timestamp() + 179  # two minutes after the first attempt
        c.pending[FREQUENCY] = (50, deadline)
        for _ in range(4):
            await c._write(FREQUENCY, 50)
        assert len(calls) == 3
        assert c.pending[FREQUENCY] == (50, deadline)


async def test_refusal_reason_is_reported(hass, installed, monkeypatch):
    entry, _ = installed
    await enable(hass, entry)
    c = entry.runtime_data

    async def refuse(*args, **kwargs):
        raise HomeAssistantError("Value out of range")

    async with c.lock:
        monkeypatch.setattr(type(hass.services), "async_call", refuse)
        report(hass, c.config["alarm_entity"], "50")
        report(hass, c.config[HEATER], "3")
        c.pending.clear()
    await c.async_refresh()
    assert not c.enabled and c.error == "write_failed: Value out of range"


async def test_unacknowledged_frequency_release_is_resent_then_reported(
    hass, installed, monkeypatch
):
    entry, calls = installed
    await enable(hass, entry)
    c = entry.runtime_data
    async with c.lock:
        monkeypatch.setattr(
            type(hass.services), "async_call", unacknowledged(hass, calls, apply=False)
        )
        report(hass, c.config["priority_entity"], "HEAT")
        report(hass, c.config[FREQUENCY], "50")
        c.pending.clear()
        calls.clear()
    with pytest.raises(HomeAssistantError, match="release"):
        await c.async_set_enabled(False)
    sent = [call for call in calls if call["entity_id"] == c.config[FREQUENCY]]
    assert sent == [{"entity_id": c.config[FREQUENCY], "value": 120}] * 2
    assert not c.enabled and c.error == "frequency_release_failed"


async def test_tuning_with_an_unbound_optional_source_keeps_control_on(hass, installed):
    entry, _ = installed
    c = entry.runtime_data
    data = {key: value for key, value in entry.data.items() if key != "periodic_stop_entity"}
    hass.config_entries.async_update_entry(entry, data=data)
    await hass.async_block_till_done()
    await enable(hass, entry)
    assert c.enabled and "periodic_stop_entity" not in c.config
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "comfort"}
    )
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"comfort_target": 23, "heater_cap": 4, "heat_bias": 0}
    )
    await hass.async_block_till_done()
    assert c.config["comfort_target"] == 23
    assert c.enabled and c.error == ""


def test_device_version_matches_the_released_version():
    manifest = Path(const.__file__).with_name("manifest.json")
    assert json.loads(manifest.read_text())["version"] == const.VERSION
