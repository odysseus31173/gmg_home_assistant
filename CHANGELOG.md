# Changelog

## v1.1.0

### Added
- **Low pellet alarm:** `binary_sensor.<serial>_low_pellets` turns on (device class *problem*)
  when the grill reports its low-pellet warning (warning code 128).
- **Fire state sensor:** `sensor.<serial>_fire_state` shows `off`, `startup`, `running`,
  `cool_down`, `fail` or `cold_smoke` (byte 32), with the raw value as an attribute.
- **Mode sensor:** `sensor.<serial>_mode` shows `off`, `on`, `fan_cooldown` or `cold_smoke`
  (byte 30). Cold smoke and the post-cook fan cooldown no longer look the same.
- **Warning sensor:** `sensor.<serial>_warning` shows `none`, `low_pellets`, `fan_overload`,
  `auger_overload`, `ignitor_overload`, `low_battery`, `fan_disconnected`, `auger_disconnected`
  or `ignitor_disconnected`. Unrecognized codes show as `other`, with the number in `raw_value`.
- **Grill `hvac_action`:** `heating` when on, `fan` during cooldown or cold smoke, `off` otherwise.
- **New grill attributes:** `mode` and `warn_code` (the full 4-byte warning code).
- **Tests** (`tests/test_sensors.py`) for idle, low pellets, cold smoke, cooldown, unknown
  warnings and the grill being offline.

### Notes
- The new entities reuse the existing status poll, so the grill still gets one request per
  update. They're added automatically when Home Assistant finishes starting, with no YAML changes.
- Cold smoke is still started from the grill entity by choosing the **Fan only** mode.
- The fire-state and warning values come from community reverse-engineering of the GMG
  protocol (the brandenc40 Go client, and the Aenima4six2 app and grill emulator). Low pellets
  = 128 appears in two of those sources. The other warning names are less certain.
- The shared polling code moved to `coordinator.py`.

## v1.0.9.1 (based on KyleLeMarbe v1.0.9-beta)

### Bug fixes
- **Probe 2 target sometimes ignored.** Setting probe 2's target temperature compared the value
  against probe 1's target, so the command was silently dropped when the two matched.
- **Crash when setting a probe target while the grill was offline.** The probe code read the
  grill state without checking that the grill had responded.
- **Unplugged probes showed 89°F.** The grill reports an unplugged probe as 601°F (low byte 89,
  high byte 2), and the high byte was ignored. Unplugged probes now show no temperature.
- **Probe temperatures ignored the high byte.** Probe readings and targets now combine both bytes,
  like the grill temperature does.
- **Unset probe target showed 0°F.** A target of 0 (meaning none set) now shows as blank.
- **Home Assistant stalled at startup.** Autodiscovery and the first status requests ran on Home
  Assistant's main event loop and blocked it for several seconds when the grill was off. All
  network calls now run in the background.
- **Discovery could crash.** It crashed if the host's name couldn't be resolved (common in Docker)
  or if a socket couldn't be created. Both cases are now handled and logged.
- **The `serial()` helper never fetched the serial number.** It checked for `None`, but the default
  value is an empty string.
- **An invalid probe number caused an unhandled error.** It now raises a clear `ValueError`.

### Changes
- **Deprecated temperature properties replaced.** The code now uses `native_current_temperature`,
  `native_target_temperature` and `_attr_native_temperature_unit`. The deprecation warnings are
  gone, and it's ready for Home Assistant 2027.11, when the old names stop working.
- **One status request per update.** A shared DataUpdateCoordinator polls the grill once every
  30 seconds for the grill and both probes. Before, each entity sent its own request, which
  tripled the traffic and could leave entities briefly out of sync.
- **Entities show unavailable when the grill doesn't respond.** If the grill is off at startup,
  setup still finishes, and the entities recover on their own once the grill answers.
- **Errors appear in the Home Assistant UI.** Setting a temperature while the grill is off, or
  before it reaches 150°F, now raises a visible error instead of only writing to the log.
- **Autodiscovery warns when it finds nothing.** A warning tells you to check the network or set
  `host`.
- **New grill attributes:** `power_state`, `fire_state`, `fire_state_percentage`, `warn_state`,
  `ip_address`.
- **New probe attribute:** `plugged_in`.
- **Probe modes made consistent.** Probes now list `heat` as a mode, since they already reported
  it. Changing a probe's mode directly is refused, because it follows the grill.
- **Commands refresh state immediately.** After a command, the integration polls right away
  instead of waiting up to 30 seconds.
- **Tests added** (`tests/test_local_fixes.py`), using a real Daniel Boone status packet
  (firmware DB02SUF02.3). They cover the shared poll, unplugged probes, setting probe 2,
  high-byte temperatures, the grill being offline at boot, and commands refused while the grill
  is off.

### Unchanged
- YAML configuration, entity IDs and unique IDs (no reconfiguration needed).
- The 140°F check before allowing set temperature changes.
- With `host` set and no `grill_name`, the entity is still named `GMGGrill` (set `grill_name` to
  your grill's serial number to avoid collisions between grills).
- Remote power on/off and cold smoke behavior.
- No `climate.turn_on` support was added, so voice assistants and "turn on all" can't light the grill.
