# HA brands PR for Load Juggler (JUG-25)

Ready to copy into a fork of https://github.com/home-assistant/brands:

    custom_integrations/dynamic_ocpp_evse/icon.png      256 x 256, PNG (RGBA)
    custom_integrations/dynamic_ocpp_evse/icon@2x.png   512 x 512, PNG (RGBA)

The folder name must equal the integration's domain (`dynamic_ocpp_evse`, manifest.json).

## Steps (on GitHub, as LeoAlioth)

1. Fork home-assistant/brands, branch `add-dynamic-ocpp-evse`.
2. Copy the `custom_integrations/dynamic_ocpp_evse/` folder from here into the fork.
3. Commit, push, open a pull request against `master`, filling in the template's checklist.

## Pull request text

Title: Add Load Juggler (dynamic_ocpp_evse) custom integration icon

Body:

Adds the icon for the custom integration Load Juggler (domain `dynamic_ocpp_evse`),
https://github.com/LeoAlioth/Load-Juggler - dynamic load management for EV chargers
(OCPP), smart plugs and other loads from solar, battery and grid limits.

- `icon.png` 256 x 256 and `icon@2x.png` 512 x 512, PNG (RGBA).
- The integration has no separate logo, so only the icon is added.
