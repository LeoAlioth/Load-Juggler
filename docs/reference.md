# Load Juggler - reference

The detail behind the [README](../README.md): the Variable Load, off-grid sites, several inverters, the battery and
the battery charge advice, every setting, services with automation examples, and troubleshooting. How each operating
mode behaves is in the [Charge Modes Guide](../CHARGE_MODES_GUIDE.md), how power is split in the
[Distribution Modes Guide](../DISTRIBUTION_MODES_GUIDE.md).

- [Variable Load](#variable-load)
- [Off-grid support](#off-grid-support)
- [Multiple inverters](#multiple-inverters)
- [Battery system support](#battery-system-support)
- [Battery charge advice and the SOC ceiling](#battery-charge-advice-and-the-soc-ceiling)
- [Configuration reference](#configuration-reference)
- [Services & automations](#services--automations)
- [Troubleshooting](#troubleshooting)

## Variable Load

A load Load Juggler cannot reach by OCPP, a plug or a climate entity - a charger on Modbus, a heater, a battery or inverter charge setpoint - is a **Variable Load** (*Add Variable Load*). One settings page; everything but its bounds and legs is optional:

- **Setpoint entity** (a `number` or `input_number`) in **amperes per leg** or **watts** over its legs. Without one the device is **output-only**: nothing is written, and the allowance is only published.
- **Minimum / maximum** in the setpoint unit, its **legs** (L1-L3 to site phases, as for a charger; a single-phase device on any phase uses L1), priority.
- **Readings**: a current sensor per leg, or a power sensor; without either the device is taken to draw what it was allowed. A **connected** binary sensor (off = no demand) and a **charging** one (off = claims nothing, but may start).
- **Update frequency** (minimum time between writes), a **re-send interval** for a device that falls back to a safe value when its setpoint is not refreshed, a fixed **bias** for a device that delivers less than it is told, and an optional **fallback setpoint** written when Load Juggler lets go of it (the entry reloaded, removed or disabled).

With a current sensor per leg it is allocated on the legs it is **drawing on** (over 1 A): a three-phase charger switched to one phase gets a single-phase allowance, and keeps it while it pauses, until its connected sensor goes off. When it starts drawing on more legs, the allowance is cut at once (to 0 where a phase has no room for the minimum) and climbs from the minimum through the ramp. With only a power sensor, or none, it is allocated on all its configured legs. With the grid CTs unavailable past the stale timeout a running device keeps its minimum, as a charger does.

It runs the charger's modes - Standard, Solar Priority, Solar Only, Excess - plus **Hold**, which sets the setpoint to 0 (to the entity's own minimum when it cannot take 0). Because it is allocated like any modulating load, the main fuse, circuit groups and the power budget apply as for a charger.

Its sensors: **Allowed Current** (the lowest across the legs in use), **Allowed Current L1/L2/L3** (devices with more than one leg; the same current on every leg it is drawing on, 0 on the others), **Allowed Power** (over the legs it is drawing on), **Allowed Percent** of its maximum, and **Phase Advice** - `single` or `multi` with the reason as an attribute: multi above 4000 W, single below 2000 W, the last advice held between them and changed at most every 10 minutes (all settings). The advice reads the power the device is allowed, except while it runs on fewer legs than it has: then it reads what it could be allowed on all its legs (the room every one of them has within the site limits and its mode, up to its maximum), so a charger on one phase is told to switch back once three phases could take more than the threshold. The advice is advice only: Load Juggler never switches a device's phases; an automation of yours can.

**Known limits.** When the device switches itself to more legs, the new legs can overload for a cycle or two before a reading shows it; Load Juggler then cuts or stops it at once. Without a *connected* sensor the legs it last drew on are remembered until it draws again, so a device stopped on one phase and restarted on three hits that same short overload. The fallback setpoint is written when the entry unloads, not when Home Assistant shuts down.

## Off-Grid Support

Load Juggler works on off-grid installations. When no grid CT entities are configured:
- Active phases are inferred from inverter output entities
- Grid current is treated as 0A (same calculation engine, no separate code paths)
- Solar production is derived from inverter output less its battery power (`solar = inverter - battery`), on either wiring: with no grid, the inverter's output is everything the site draws from it. Without a battery power sensor (and with a battery configured) nothing splits the two, and Solar Power and Solar Remaining Power read unknown. With no battery at all, what solar loads may use is the sun less the house. Where nothing measures the spare sun (inverter output sensors alone, or a solar sensor alone), a waiting load is started by trying: it is offered its minimum and keeps it only if production follows, and each failed try in a row doubles the wait before the next, up to 30 minutes. A solar production sensor beside the inverter output sensors measures the spare sun, so nothing needs trying.

Configure inverter output entities on the inverter entry. The hub status sensor shows "Off-grid mode" when no grid CTs are present.

**A grid-tied site that loses its grid**: with the hub's *Grid present sensor* set, every cycle it reads `off` / `false` runs exactly as off-grid (the CT phases count as 0 A and keep the phase count); the hub status reads *Grid lost - running on battery*.

**A generator on the grid input** (a backup generator wired to the inverter's AC input, as on a Victron MultiPlus): put the AC-in power or current sensors in the hub's phase fields, tick *Grid sensors read a generator* and set the *Generator rating*. The site stays off-grid in every respect - no export, Excess on the battery side only - and the generator adds a supply of its own: its rating less what it carries now (the AC-in reading) is the room it still has, and our loads' draws are not taken off that reading. While the sensors are unavailable, as a Victron's are with no source connected, the site behaves exactly as off-grid does without one.

## Multiple Inverters

A site can have several inverters - typically an older AC-coupled string inverter plus a newer hybrid with a battery. Each is added as its own **Inverter** entry linked to the hub (*Add Inverter / Home Battery* in the setup menu), carrying everything physically attached to it: capacity, per-phase limit, output sensors, optional input sensors (or a tick that the grid flows through it), its PV array (production sensor) and optionally its battery (SOC/power sensors, charge/discharge limits, full-SOC, capacity).

The hub keeps only what is site-wide - the grid connection, export limit and SOC hysteresis - on a single **Hub Settings** page.

The hub aggregates the whole fleet: capacities and outputs sum, solar production is each inverter's own sensor when it has one and derived from its output otherwise (output less input less its own battery flow), and the hub's battery sensors are fleet aggregates - SOC is capacity-weighted across all batteries. Excess mode counts each battery's charge capacity only while *that* battery is below *its* full SOC, and discharge capacity only for batteries above the site minimum. The SOC Target / SOC Min sliders and Allow Grid Charging switch remain hub-level site policy applied to the fleet.

Each inverter device gets its own sensors: Solar Production, Battery SOC/Power, and - with an export limit set - the **Recommended Battery Charge Rate Limit** for *its* battery (the fleet limit split by the room each battery has left under its ceiling).

**Upgrading:** a hub configured the classic way (inverter/battery/solar fields on the hub itself) is migrated automatically on startup - those fields move onto an inverter entry, and the hub's sensors keep their entity IDs as fleet aggregates. No manual steps.

## Battery System Support

- **Battery SOC monitoring** - tracks current battery state of charge
- **SOC target management** - respects minimum battery charge levels
- **Intelligent discharge control** - allows battery power to supplement loads when SOC is above target
- **Charge/discharge power limits** - configurable maximum battery charge and discharge rates
- **Grid charging control** - optional switch to allow/disallow charging from grid power
- **SOC hysteresis** - prevents oscillation when battery SOC hovers near thresholds

Battery entities (SOC Target, SOC Min, Allow Grid Charging) are only shown when a battery sensor is configured.

## Battery charge advice and the SOC ceiling

Load Juggler does not forecast PV clipping itself (it did until 2.1.8). How full the battery should get is worked out by the hub's *Forecasts* part (Load Insights until 3.0.0): its **Max SOC** sensor leaves room under 100 % for the sun the site cannot export, and Load Juggler follows it. Switch on each inverter's **Normal SOC ceiling source** to read it (or pick another sensor in the field). If the configured source does not exist (for example one still pointing at the removed *Recommended Battery Max SOC*), a repair in Home Assistant names the inverter after 10 minutes; its SOC slots keep what they hold meanwhile.

With a grid export limit set (not 0), each battery inverter publishes a **Recommended Battery Charge Rate Limit** (W):

- **Below the ceiling** the battery charges at full rate.
- **At or above it** (capacity-weighted across the fleet) the battery takes only what the site would otherwise have to curtail: the surplus beyond the setpoint, one *Excess trigger margin* under the export limit, with an engaged Excess load served first, watt for watt. So the room above the ceiling - the buffer for a forecast that under-reads - fills only from production nothing else can place. It releases to full rate once the house has taken the battery a couple of percent back below the ceiling.

Without a ceiling source the ceiling is 100 %. The advice stands down while a planned outage or a periodic full charge wants the battery full, on a zero-export site (0), and off-grid.

### Writing the limit to the inverter

By default this is advice only - feed it to your inverter with an automation if you like. An inverter entry can also apply it itself: on its **Battery Charge Management** page, point *Battery charge limit entity* at the inverter's own maximum-charge-current number (Deye: `Battery Max Charge Current`), pick whether that register takes DC amps or watts, and give it a battery voltage source for the conversion. That adds a **Battery Charge Control** switch to the inverter device.

Nothing is written until you turn that switch on. While it is on, the recommended charge rate limit is written to the register and the normal value (a value you configure, or the register's own maximum) is restored as soon as the advice releases. Writes are paced **directionally**, because these registers go over Modbus and some firmwares commit them to EEPROM: a *lower* limit is written only once every reading in the last *How long a reduction must hold* (default 5 min) agrees on it, and then only by the least reduction they all agree on - so a boiling kettle, a passing cloud or a car plugging in costs no write at all - while a *higher* limit is written as soon as it clears the *Write deadband* (default 5% of the normal limit), still bounded to one Excess trigger margin per write. The one exception is the cap **engaging**: that is protection, and it lands immediately. A **Charge Control** sensor on the inverter measures the register itself in its own unit (amps or watts), so it graphs and earns long-term statistics, with the control's standing (`off` / `idle` / `limiting`) as a `control_state` attribute beside it.

While the limit is engaged the value is **direct feedback on your own meter**, and it holds no history at all. Each cycle it permits what the battery is already absorbing plus whatever *reconstructed* export is running over the setpoint (the export limit less the Excess trigger margin) - reconstructed being the same draws-credited-back figure the Excess trigger uses, so your own loads can never steer it. That lands export on the trigger point in one step whatever the house happens to be doing, and it needs no guess about the house. A battery that is *selling* rather than absorbing simply makes the first term negative and the value floors at zero - a charge cap cannot force a discharge. The volatility a live meter brings is absorbed at the register instead (see the pacing above), which is why nothing here has to be slow: a cloud, a kettle or a car is answered honestly and then forgotten. It does need your inverter's **Battery power entity**; without one the value falls back to the export error alone, which is conservative - a real surplus is then admitted only as fast as the meter shows it.

The two features meet in Excess mode: while the limit is engaged, Excess counts only the charge rate the register actually permits, not the battery's plate rating. A battery held at its ceiling is exactly when the site has surplus it cannot place, so it is when Excess-mode loads (EVSE, plug, tank boost, power station) engage - where counting the forbidden rate would have locked them out for as long as the hold lasts. Advice alone changes nothing: with the switch off, the battery really does still charge at its plate rating.

**Your inverter's work mode.** The charge control assumes the work mode keeps battery discharge off the meter - a Deye in *Zero-Export-to-CT*, or any equivalent self-consumption mode where the pack serves the house and never sells. Both places the site's own readings feed a decision are robust to a battery that does sell: the Excess verdict counts only **solar** export (the pack's discharge is netted off the meter reading, so stored energy can never start an Excess load), and the charge limit treats a discharging pack as exactly that - the value it would need is a discharge, which a charge cap cannot ask for, so it floors at zero instead of chasing the meter. What is *not* supported is running a sell-down **underneath** the charge control: a work mode or automation that actively empties the battery below its destination while this control is trying to hold or refill it is two controllers fighting over one pack, and which one wins depends on which wrote last. Arm the charge control or the sell-down, not both at once.

The charge *rate* is the register every hybrid exposes. Where a real SOC ceiling exists, the same page can write that instead - or as well. On a Deye the ceiling is not one register but one per **time-of-use slot**, so *Battery SOC ceiling entities* takes a list: select every slot the battery may charge in and the *Normal SOC ceiling source* (the Forecasts part's Max SOC) is written to all of them together, and follows it as it moves. If the source is configured but unavailable, nothing is written that cycle rather than a ceiling being guessed. With *discharge floor* semantics (a Deye's slot SOC) a slot you raised by hand above the source is never lowered. A separate **Battery SOC Control** switch arms it (default off), writes are paced by the same interval setting with a deadband applied per slot. A **SOC Control** sensor reports the ceiling being enforced, with each slot's read-back as an attribute.

**Grid charging permit.** On a Deye a slot's SOC with grid charging allowed means "grid-charge up to here": a floor raised above the battery's SOC imports to fill it, at any hour. *Grid charging permit entities* (same page, *Grid charging*) takes the switch or select that allows it - the battery's *Grid Charging* switch, or each slot's *Charging* select. Set, Load Juggler keeps grid charging **off** and turns it on only for a reason: the battery SOC under *Grid charge below SOC* (15 % by default, off again 5 points above), or a deliberate lift - the periodic full charge or a planned outage. A slot SOC is then only a discharge floor, so a floor that follows a forecast target holds energy but never buys it. For a select, *Select option meaning on / off* name its options (Deye: *Grid* / *Disabled*). It needs the Battery SOC Control switch on; left empty, grid charging is not touched.

## Configuration Reference

### Hub (Site) Settings

| Field | Description | Default |
|---|---|---|
| Phase A/B/C current entity | Grid current sensors (A or W, auto-converted) | - |
| Main breaker rating | Maximum current per phase (A) | 25A |
| Phase voltage | Voltage per phase (V) | 230V |
| Max import power entity | Template sensor for grid import limit (W) | - |
| Grid export limit | Physical/contract export ceiling - Excess triggers at limit − margin, and it enables the battery charge advice. Empty = no limit (both off); 0 = zero export: Excess judges the battery alone, and there is no charge advice. A 0 stored before 2.1.8 meant no limit and is cleared on update | empty |
| Phases are billed | *Individually* (each phase metered on its own - a single-phase Solar or Excess load uses only its own phase's surplus) or *Sum of all phases* (the meter nets the phases - Solar and Excess loads use the site's net surplus on any phase; an importing phase counts against the others). Breakers, the import limit and the export limit stay per phase either way (GitHub issue 23) | Individually |
| Excess trigger margin | How far below the export limit Excess mode engages (W) | 500W |
| Invert phases | Flip CT polarity if installed backwards | Off |
| Grid present sensor | A binary sensor or sensor reading `off` / `false` while the grid is gone (JUG-53). While it does, the cycle runs as off-grid: the CT phases count as 0 A, no grid headroom, loads only from solar and the battery above its minimum, no export-based Excess, and neither the full charge nor the outage pre-charge lifts the SOC slots. Hub status *Grid lost - running on battery* (a real fault wins). Unavailable or unknown: present | none |
| Grid sensors read a generator | The phase sensors measure a backup generator feeding the inverter's AC input, not a grid. The site stays off-grid (nothing is exported to it); the generator is one more supply, capped at its rating, and counts for nothing while its sensors are unavailable (generator off) | Off |
| Generator rating | Most current the generator may deliver per phase (A) - on a Victron, the AC input current limit. Used instead of the main breaker rating when the box above is ticked | 6A |
| Distribution mode | How to allocate power between loads | Priority |
| Solar/Excess grace period | How long Solar/Excess loads keep running at minimum when conditions lapse (min) | 5 |
| Battery SOC hysteresis | SOC change before triggering mode switches (%) | 3% |
| Planned outage calendar or sensor | A calendar or binary sensor saying when the grid will be lost (for example an outage integration's calendar or *Planned outage active*). Grid-tied sites with a battery pre-charge it to full while a window is within the lead time or running: the SOC ceiling slots are lifted to full (with SOC control armed), the charge-rate cap is released, and Solar Only / Solar Priority loads wait for the battery (Standard loads are as ever). A calendar gives the start ahead; a binary sensor only the running window, unless it has a `next_start` attribute. Does not touch any Storm Reserve switch. Unavailable or unknown: no window | none |
| Pre-charge lead time | Hours before the window starts (calendar, or the sensor's `next_start`) when pre-charging begins (h) | 6 |
| Hold after the window | Hours after the window ends before the ceiling and the loads return to normal (h) | 1 |
| Full charge every | Days between full charges (JUG-52; 0 = off). Grid-tied sites with a battery: once this many days have passed since the battery was last at the hub's Full SOC (*Last Full Charge* sensor, restored across restarts; a hub with no stamp yet counts from the first cycle), the allocation runs on Full SOC as the target, exactly as before a planned outage - Solar Only / Solar Priority loads wait, Standard loads as ever. Hub status *Full charge due (last full N days ago)* | 14 |
| Full charge grid start | Hour (0-23, local) from which a full charge still due lifts the SOC ceiling slots to full through the outage pre-charge path (charge-rate cap released, early starts and catch-up stand down) - only while the grid is present. It holds past midnight until the SOC has stayed at Full SOC for *Hold at full*, which restamps *Last Full Charge*; the slots then return by the ordinary rule. Hub status *Full charge running* | 22 |
| Hold at full | Minutes the battery must stay full without a break before the full charge counts as done (*Last Full Charge* restamped); the slots stay at full until then, so the BMS can balance at the top. 0: done on reaching full | 60 |
| Finish under charge power | Full means the SOC at Full SOC AND the battery charge power under this (W): one still taking a few hundred watts at 100 % is absorbing / top balancing. 0, or no battery power sensor: the SOC alone | 100 |

### Inverter Settings

One entry per inverter - everything physically attached to it, including its PV array and battery.

| Field | Description | Default |
|---|---|---|
| Inverter max power | Total inverter capacity (W) | - |
| Inverter max power entity | Optional sensor (W/kW) read each cycle instead of *Inverter max power*; an automation can lower it on an over-temperature alarm | none |
| Inverter max power per phase | Per-phase inverter limit (W) | - |
| Inverter supports asymmetric | Can inverter balance power across phases | Off |
| Inverter output phase A/B/C entity | Per-phase inverter output sensors (optional) | - |
| Inverter input phase A/B/C entity | What the inverter draws from the grid side, per phase (optional; a PV inverter has none) | none |
| Input is the grid meter | The grid flows through this inverter, so its input is the grid meter reading (one inverter per hub) | off |
| Solar production entity | This inverter's PV power sensor (optional - derived from its output otherwise) | - |
| Battery SOC entity | Battery state of charge sensor | - |
| Battery power entity | Battery charge/discharge power sensor (W) | - |
| Battery max charge/discharge power | Battery power limits (W) | 5000W |
| Battery full SOC | SOC at/above which this battery counts as full (%) | 97% |
| Battery capacity | kWh this battery's SOC spans; weights the fleet SOC | 0 |
| Battery capacity sensor | Optional Wh/kWh sensor for the capacity (e.g. installed Ah x SOH x nominal V); replaces the figure while it reads, keeps its last reading when unavailable | - |
| Battery charge limit entity | Inverter register to write the recommended charge rate limit to (optional) | - |
| Charge limit unit | What that register expects - DC amps or watts | A |
| Battery voltage entity / nominal voltage | Source for the watts↔amps conversion | - / 51.2V |
| Normal charge limit | Value restored when the limit releases (0 = the register's own max) | 0 |
| How long a reduction must hold | A lower charge limit is written only when every reading in this window agrees (s); also the write pacing for a release and for the SOC ceiling | 300 |
| Write deadband | Minimum change worth a write, as % of the normal limit | 5% |

### EVSE Load Settings

| Field | Description | Default |
|---|---|---|
| EVSE current import entity | OCPP current import sensor | - |
| EVSE current offered entity | OCPP current offered sensor | - |
| OCPP device ID | Device ID for OCPP service calls | - |
| Min/Max charge current | Charger operating range (A) | 6A / 16A |
| Priority | Distribution priority (1=highest) | 1 |
| L1/L2/L3 phase mapping | Which site phase each charger leg uses. L1 is required; leave L2/L3 empty for a 1- or 2-phase charger. Two legs cannot share a phase | A/B/C |
| Minimum time between phase changes | Three-phase chargers that can switch: with a car connected the phase count changes at most once in this time, in either direction (minutes) | 15 |
| Extra power needed to go back to three phases | On one phase, back to three only when three would give at least this much more power than one phase gets now, every leg at its minimum, for 5 minutes (W, 100 W steps) | 1000 |
| Send the phase count in charging profiles | Profiles carry `numberPhases`. Off: as before 2.1.7, and phase switching cannot work | On |
| Charge rate unit | Amps or Watts (auto-detected) | Auto |
| Profile validity mode | Absolute (timestamp) or Relative (duration) | Absolute |
| Start charging sessions | Whether Load Juggler starts a session (charge control) at a plug-in: Auto (learns whether the charger starts its own - waits 15 s, then sends it and from then on at once), Always (at once), Never | Auto |
| OCPP profile timeout | Profile validity duration (seconds) | 120 |
| Charge pause duration | Minimum pause before restart (minutes) | 3 |
| Stack level | OCPP charging profile stack level | 2 |

### Smart Plug Load Settings

| Field | Description | Default |
|---|---|---|
| Plug switch entity | The on/off switch entity | - |
| Power monitoring entity | Power sensor for the plug (optional, auto-detected) | - |
| Restart if it stops drawing | Power-cycles the plug - off for 30 s, then on - once it has drawn under 10 W for *Restart after* while Load Juggler wants it on and its switch is on: for a device behind the plug that cuts out on its own (an EV charger on over-temperature) and stays off with the relay on. Only a load that drew lately (at least a tenth of its usual draw - the absorption rate sensor, else the set power - in the 30 minutes before) is restarted; the restarts then back off to 1, 3, 6, 12 and 24 hours apart, staying at 24, until the load draws again for 5 minutes or the setting is toggled. The Status sensor shows *Restarted (no draw 10 min)* and a `restart_count` attribute. Needs the power monitoring entity | Off |
| Restart after | How long the plug must draw under 10 W before it is restarted (minutes) | 10 |
| Priority | Distribution priority (1=highest) | 1 |

### Phase switching (three-phase OCPP chargers)

A three-phase charger that answers `true` to `ConnectorSwitch3to1PhaseSupported` (a go-eCharger V4 does) gets a **Phase Switching** select: *Auto* charges on one phase (its L1) when three phases would pause it and one would not, and goes back to three as the setting above says; *Three phases* never switches; *One phase* always charges on L1 (with a car on three phases it still waits out the minimum time). The select is unavailable until the charger has said it can switch. The **Last Switch to One Phase** sensor shows when it last went to one phase (unknown: never), its `switches` attribute how many times, and the **Phase Mask** sensor's `phase_switching`, `phases_in_use` and `phase_switch_reason` attributes say what it is doing and why. The charger is held at 0 A for at least 60 s before a switch. Details and the reasoning: [CHARGE_MODES_GUIDE.md](../CHARGE_MODES_GUIDE.md).

## Services & Automations

### Available Services

| Service | Description | Parameters |
|---|---|---|
| `dynamic_ocpp_evse.set_operating_mode` | Change a load's operating mode | `entry_id`, `mode` (Standard/Continuous/Solar Priority/Solar Only/Excess) |
| `dynamic_ocpp_evse.set_distribution_mode` | Change hub distribution mode | `entry_id`, `mode` (Shared/Priority/Sequential - Optimized/Sequential - Strict) |
| `dynamic_ocpp_evse.set_max_current` | Set charger max current | `entry_id`, `current` (A) |
| `dynamic_ocpp_evse.set_min_current` | Set charger min current | `entry_id`, `current` (A) |
| `dynamic_ocpp_evse.reset_ocpp_evse` | Reset charger profiles | `entry_id` |
| `dynamic_ocpp_evse.move_priority` | Move a load one place sooner or later in the hub's priority order (what the Priorities card's arrows call) | `entity_id` (any entity of the load), `direction` (`up` / `down`) |

The `entry_id` is the config entry ID of the hub or load. You can find it in the URL when viewing the integration entry in Settings, or by inspecting the device info.

### Using the Select Entity (Alternative)

You can also change modes directly via the select entity in automations:

```yaml
action:
  - service: select.select_option
    target:
      entity_id: select.dynamic_ocpp_evse_<charger_name>_operating_mode
    data:
      option: "Standard"
```

### Common Automation Examples

#### Time-of-day charging (free power hours)

```yaml
automation:
  - alias: "Charge at max during free hours"
    trigger:
      - platform: time
        at: "11:00:00"
    action:
      - service: select.select_option
        target:
          entity_id: select.dynamic_ocpp_evse_garage_charger_operating_mode
        data:
          option: "Standard"

  - alias: "Switch to Solar Only after free hours"
    trigger:
      - platform: time
        at: "14:00:00"
    action:
      - service: select.select_option
        target:
          entity_id: select.dynamic_ocpp_evse_garage_charger_operating_mode
        data:
          option: "Solar Only"
```

#### Tariff-based charging (cheap night rate)

```yaml
automation:
  - alias: "Standard mode during cheap tariff"
    trigger:
      - platform: time
        at: "23:00:00"
    action:
      - service: select.select_option
        target:
          entity_id: select.dynamic_ocpp_evse_garage_charger_operating_mode
        data:
          option: "Standard"

  - alias: "Solar Priority during expensive tariff"
    trigger:
      - platform: time
        at: "07:00:00"
    action:
      - service: select.select_option
        target:
          entity_id: select.dynamic_ocpp_evse_garage_charger_operating_mode
        data:
          option: "Solar Priority"
```

#### Mixed-mode: daily driver + pool heater

```yaml
automation:
  - alias: "Morning: car charges fast, pool heater waits for sun"
    trigger:
      - platform: time
        at: "06:00:00"
    action:
      - service: select.select_option
        target:
          entity_id: select.dynamic_ocpp_evse_garage_charger_operating_mode
        data:
          option: "Standard"
      - service: select.select_option
        target:
          entity_id: select.dynamic_ocpp_evse_pool_heater_operating_mode
        data:
          option: "Solar Only"
```

## Troubleshooting

### Charger rejecting profiles

**Symptom:** Logs show `SetChargingProfile` response `Rejected`

**Solutions:**
1. Press the **Reset OCPP EVSE** button to clear existing profiles
2. Check the charge rate unit - some chargers (e.g., Huawei) only accept Watts, not Amps. The integration auto-detects this, but you can manually set it in charger settings.
3. Try switching profile validity mode from Absolute to Relative (or vice versa)

### Current oscillating / unstable

**Symptom:** Charger current toggles rapidly between values

**Cause:** Charger's internal clock drifts, causing the OCPP profile to expire mid-session

**Solution:** Switch profile validity mode to **Relative** (duration-based) in charger settings

### Solar Only mode not charging

**With battery:** Battery SOC must be at or above the target SOC before Solar Only mode will allocate power.

**Without battery:** Export power must exceed the load's minimum current. Check your grid current sensors.

### Solar Priority mode charging too fast/slow at night

**Expected:** Solar Priority mode charges at the minimum rate when no solar is available. If it's charging faster, check that grid current sensors are reading correctly and the invert_phases setting is correct.

### Hub status sensor shows warnings

The hub creates a **Status** sensor that shows the site health:
- **OK** - everything is configured and working
- **Initializing** - first calculation cycle hasn't completed yet
- **No power measurement** - no grid CTs, inverter output, or solar entity configured
- **Grid sensors unavailable** - configured grid CT sensors are returning unavailable/unknown. Chargers hold last known values for 60s, then fall to minimum current as a safety measure.

Check the sensor's `warnings` attribute for details.

### Charging Status says "readout stuck"

**Symptom:** a charger's *Charging Status* reads, for example, "Charging (readout stuck - controlled on assumed current)"

**Cause:** the charger goes on obeying its charging profiles while the current or power it reports has stopped changing. Load Juggler controls it on the current it was told to draw and reserves that in full, so the other loads stay inside your limits. *Current Managed Power*, *Household Power* and the charger's *Allocated Current* show estimates meanwhile, with an `estimated: true` attribute, and the charger's *Available Current* sensor carries the details as `readout_*` attributes.

**Solution:** nothing is needed to recover - it ends by itself once the reading moves again, or when the car is unplugged. If it keeps happening, check the charger's meter values in its OCPP settings or firmware.

### No entities showing up

After adding the integration, entities are created automatically. If battery-related entities don't appear, it's because no battery sensor is configured - this is intentional to keep the UI clean.

### "Allow Grid Charging" - what does it do?

This switch only affects systems with home batteries, in Standard and Solar Priority modes:
- **ON**: Charging uses all available power including grid import
- **OFF**: Charging stops when it would require grid import (only uses solar + battery discharge above target SOC)

For more troubleshooting tips, see the [Charge Modes Guide](CHARGE_MODES_GUIDE.md#troubleshooting).

