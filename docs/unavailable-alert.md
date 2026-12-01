# Alert: press the pair button

After a Home Assistant restart or host reboot the meter sometimes stops advertising, even on USB power. Home Assistant then has
nothing to connect to, and the entities stay `unavailable`. Unplugging the meter does not wake it; its **pair button** does, and
the next read succeeds within seconds (seen 2026-12-01).

This automation sends a phone notification in two cases:

* the meter has been `unavailable` for 10 minutes while Home Assistant was running, and
* the meter is still `unavailable` or `unknown` 5 minutes after Home Assistant starts. The first trigger alone misses this case,
  because it ignores changes from `unavailable`/`unknown`, which is where the entities start after a restart.

Replace `sensor.soilx_62d5_soil_moisture` with your meter's moisture entity and `notify.mobile_app_iphone2` with your own notify action.

```yaml
alias: "Alert: soil meter unavailable 10 min"
description: >-
  Notify to press the SoilX meter pair button when it has been unavailable for 10 minutes, or is still unavailable 5 minutes
  after HA starts (the meter stops advertising after HA restarts). Ignores transitions from unavailable/unknown, so one alert
  per outage.
triggers:
  - trigger: state
    entity_id: sensor.soilx_62d5_soil_moisture
    to: unavailable
    for:
      minutes: 10
    not_from:
      - unavailable
      - unknown
    id: went_unavailable
  - trigger: homeassistant
    event: start
    id: ha_started
conditions: []
actions:
  - if:
      - condition: trigger
        id: ha_started
    then:
      - delay:
          minutes: 5
      - condition: state
        entity_id: sensor.soilx_62d5_soil_moisture
        state:
          - unavailable
          - unknown
  - action: notify.mobile_app_iphone2
    continue_on_error: true
    data:
      title: Soil meter
      message: >-
        The SoilX soil meter is not connected. Press the pair button on the meter; HA reads it within seconds.
        (USB replug does not wake it.)
mode: single
```
