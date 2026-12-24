# Changelog

## 0.1.5 - 2026-12-24

- A missing, stale or non-Auto pump mode noticed in the middle of a cycle now pauses
  control and resumes by itself, as already documented for the start of a cycle.
  Previously it latched control off; in production a short network outage did so
  for 16.5 hours. Competing writers, refused writes and storage failures still
  stop control.
- Losing contact with the pump discards unconfirmed writes, and current values are
  decided afresh on recovery. Otherwise only a readback taken after the five-minute
  deadline counts as proof that a write did not land.
- An unacknowledged write gets a last resend two minutes after the first attempt.
- Control can be enabled again after an unconfirmed write; the expired write used to
  stop it again at once.
- Reloading the integration during a write no longer leaves control off.
- Saving a tuning page with an unbound optional source no longer counts as changed
  bindings, which switched control off.
- Turning control off resends an unacknowledged frequency release once and reports a
  failure instead of ignoring it.
- A write cancelled before it was sent no longer uses up its cooldown.
- The error attribute gives the reason instead of only `HomeAssistantError`.
- Home Assistant shutdown is no longer logged as a controller failure, and the device
  page shows the installed version.

## 0.1.4 - 2026-11-26

- A pump write whose acknowledgement times out (NibeGW `WriteTimeoutException`)
  no longer stops control at once. The value stays pending, is resent once, and
  readback within the original five-minute deadline confirms it; if it never reads
  back, control stops as before. Refused or other failed writes still stop control
  immediately. In production a single missed acknowledgement had latched control
  off for 46 hours.

## 0.1.2 - 2026-10-22

- Read-only sustained frequency-limit overrun diagnostic with settling, freshness,
  unit and DHW-transition checks. It does not claim physical speed enforcement.
- Persistent observed DHW target-reaching records and a timestamp entity;
  incomplete cycles are discarded and hygiene success is never pump-confirmed.
- Optional observation source bindings with same-pump enabled-register discovery.
- Sustained mild room deficits qualify for existing bounded rescue after a longer
  delay. Offset ceilings, fault holds, heater limits and EV settings are unchanged.

## 0.1.0 - 2026-10-07

- Initial monitor-first Home Assistant integration for the F1255-6 3x400 V profile.
- Native preset setup and eleven options sections, room/source selectors and 35 numeric settings.
- Room demand, warm guard, actuator delays, quiet governor, separate DHW-aware fault holds and conservative electrical allowance.
- Persistent protection state, guarded takeover, single-writer reconciliation and bounded write confirmation.
- Native comfort controls, controller telemetry, redacted diagnostics and dashboard discovery attributes.
- Synthetic engine and Home Assistant framework tests; runtime-only installation ZIP.
- Monitor-first installation, explicit supervised takeover and documented rollback; public HACS custom-repository distribution.
