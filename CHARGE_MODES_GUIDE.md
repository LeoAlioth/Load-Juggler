# Load Juggler - Operating Modes Guide

For distribution modes (Shared, Priority, Optimized, Strict), see [DISTRIBUTION_MODES_GUIDE.md](DISTRIBUTION_MODES_GUIDE.md).
For circuit groups (shared breaker limits), see [DISTRIBUTION_MODES_GUIDE.md](DISTRIBUTION_MODES_GUIDE.md#circuit-groups).

## Table of Contents
1. [Operating Modes Overview](#operating-modes-overview)
2. [Standard Mode](#standard-mode) (EVSE)
3. [Continuous Mode](#continuous-mode) (Smart Plug)
4. [Solar Priority Mode](#solar-priority-mode)
5. [Solar Only Mode](#solar-only-mode)
6. [Excess Mode](#excess-mode)
7. [Hot Water Tank Modes](#hot-water-tank-modes)
8. [Power Station Modes](#power-station-modes)
9. [SG Ready Heat Pump](#sg-ready-heat-pump)
10. [Configuration Parameters](#configuration-parameters)

---

## Operating Modes Overview

Load Juggler provides per-load operating modes - each managed load chooses its own mode independently. This allows mixing modes across your loads (e.g., daily driver on Standard while a pool heater runs on Solar Only).

### Mode Urgency

When multiple loads compete for limited power, mode urgency determines allocation order:

**Standard/Continuous (highest) > Solar Priority > Solar Only > Excess (lowest)**

Within the same mode, the load's priority number decides who gets power first.

### Quick Comparison Table (EVSE)

| Mode | Without Battery | With Battery | Grid Import | Battery Discharge |
|------|----------------|--------------|-------------|-------------------|
| **Standard** | Full speed from grid + solar | Full speed, battery provides no power below min SOC | Yes | Yes (above min SOC) |
| **Solar Priority** | Min rate + solar (prevents export) | Graduated charging based on battery SOC | Minimal | Above target SOC only |
| **Solar Only** | Solar/export only (stops if import needed) | Solar only, requires battery at target SOC | No | Above target SOC only |
| **Excess** | Charge when export >= the export allowance | Charge once export **and** battery charging together reach both allowances | No | No |

### Smart Plug Modes

A smart plug is a binary on/off load, so its modes resolve to a simple on/off
decision. It has **four** modes that form a ladder - each one drains the home
**battery** to a progressively higher SOC floor, and none of them (bar
Continuous, and bar the grace window noted below) ever use the grid:

| Mode | Battery floor | With battery (hybrid or off-grid) | Without battery |
|------|---------------|-----------------------------------|-----------------|
| **Continuous** | minimum, then grid | Always on | Always on |
| **Solar Priority** | minimum | On while battery SOC is **above the minimum** | On when live solar surplus covers the plug |
| **Solar Only** | target | On while battery SOC is **above the target** | On when live solar surplus covers the plug |
| **Excess** | near-full | On while battery SOC is **at/above the "full" SOC** (default 97%) and the sun produced at least 100 W in the last 15 minutes, or the site has run out of absorption capacity | On when grid export reaches the export allowance |

**Why the battery changes things:** with a battery, the battery *is* the
surplus buffer - it stores solar. Each mode decides how deep into that buffer
the plug may dig:

- **Continuous** - a must-run load: drains the battery to its minimum SOC,
  then pulls from the grid, and stops only if neither can supply it.
- **Solar Priority** - drains the battery to its minimum SOC, then stops.
  Never uses the grid: this mode has **no grace ride-through** (by design -
  a grace hold would also bridge minimum-SOC sheds, and the minimum SOC is a
  protective floor that must act immediately), so it sheds at once on
  inverter saturation.
- **Solar Only** - drains only the band *above the target* SOC (genuine stored
  surplus), then stops. Doesn't use the grid beyond the grace window described
  below.

> **Both halves must agree:** these modes are gated on SOC **and** on the
> inverter being able to deliver it. SOC only says the energy is *stored*; if
> the inverter is already putting out its rated power (other loads saturate it),
> that stored energy has no path to the plug and the shortfall would come from
> the grid. So the plug additionally needs the inverter's rating to cover its
> own draw, judged as if the plug were off - a plug whose own draw is what fills
> the inverter keeps running, it is never asked to shed itself.
>
> **Saturation shorter than the Solar grace period rides through.** While the
> grace window runs the plug stays on, and on a grid-tied site that means it is
> briefly grid-assisted - the honest price of not flapping the relay on every
> passing peak. Saturation that outlasts the window sheds the plug. Set the
> grace period to how long you are willing to import for: 0 sheds immediately.
> Off grid there is nothing to import from, and the same shed protects the
> inverter from running past its rating.
>
> Sites with no inverter capacity configured cannot be checked and behave as
> before: SOC alone decides.
- **Excess** - runs only when the battery is essentially full (the configurable
  "full" SOC, default 97%) *and* the inverter can pass the plug's draw, or the
  site can no longer absorb its production - export at its allowance *and* the
  battery already charging as fast as it can. The absorption verdict needs no
  inverter check of its own: power the site is exporting is already on the AC
  bus, and the plug only redirects it.
  See [Excess Mode](#excess-mode) for the single comparison behind that.

This is the same on a hybrid grid-tied site and an off-grid site - only the
presence of a battery matters, not the grid connection.

Without a battery there is no buffer: **Solar Priority** and **Solar Only**
both fall back to "on when live solar surplus covers the plug" (they differ
only on a battery system), and **Excess** needs grid export above the
configured threshold.

A plug's solar mode competes for power at the same urgency tier as the
matching EVSE mode - Solar Priority at tier 2, Solar Only at tier 3 - so a
plug and an EVSE in the same mode are ordered by their configured priority
numbers.

> EVSEs are unaffected by this - they modulate charge current to the available
> solar/excess power rather than switching fully on/off.

---

## Standard Mode

**Available for:** EVSE

### Purpose
Maximum speed charging - charge as fast as possible within available power limits.

### Without Battery

**Behavior:**
- Uses all available power sources (grid + solar/export)
- Charges at maximum available current
- Respects site breaker limits and configured max current

**When to use:**
- Need fastest charging possible
- Don't care about electricity costs
- Emergency charging situations

**Example:**
```
Available Grid Import: 10A
Solar Export: 5A
Result: Charge at 15A (if charger supports it)
```

### With Battery

**Behavior:**
- Uses all available power sources (grid + battery + solar)
- Allows battery discharge for EV charging when SOC >= min threshold
- When battery SOC < min threshold: battery provides no power (acts like no-battery system)

**Battery SOC Thresholds:**
- **Below min_soc**: Battery provides no power (acts like no-battery system, still charges from grid + solar)
- **Above min_soc**: Full speed with battery discharge available

**When to use:**
- Battery is sufficiently charged for discharge
- Fast charging takes priority over battery preservation
- Time-sensitive charging needs

**Example Scenarios:**

*Scenario 1: Battery above min SOC*
```
Battery SOC: 60% (above min SOC of 20%)
Battery Max Discharge: 5000W = 22A @ 230V
Available Grid Import: 10A
Solar Export: 3A
Result: Charge at min(22A + 10A + 3A, max_current) = 35A or less
```

*Scenario 2: Battery below min SOC*
```
Battery SOC: 15% (below min SOC of 20%)
Battery contribution: 0A (battery cannot provide power)
Available Grid Import: 10A
Solar Export: 3A
Result: Charge at 13A (grid + solar only, battery protected)
```

---

## Continuous Mode

**Available for:** Smart Plug

### Purpose
Always-on operation. The load stays powered whenever it is connected.

**When to use:**
- Devices that should always run when plugged in
- Non-solar-dependent loads that still benefit from priority-based power allocation

---

## Solar Priority Mode

**Available for:** EVSE, Smart Plug

### Purpose
Economical charging that prioritizes solar production and minimizes grid export while maintaining a minimum charging rate. Formerly known as "Eco" mode.

> For a **smart plug** this mode is a binary on/off - see [Smart Plug Modes](#smart-plug-modes) for how the battery SOC band gates it. The sections below describe the EVSE's modulating behaviour.

### Without Battery

**Behavior:**
- Uses available solar/export power to prevent grid export
- Guarantees minimum charging rate even without solar
- Keeps grid import at a minimum

**Logic:**
```
target_current = max(solar_available, min_current)
If solar_available < min_current:
    Charge at min_current (small grid import)
Else:
    Charge at solar_available (no grid import)
```

**When to use:**
- Maximize use of solar production
- Minimize electricity costs
- Don't want to export solar to grid when car is available

**Example Scenarios:**

*Scenario 1: Sunny day with excess solar*
```
Solar Export: 8A available
Min Current: 6A
Result: Charge at 8A (using excess solar)
Grid Import: 0A
```

*Scenario 2: Cloudy day with minimal solar*
```
Solar Export: 2A available
Min Current: 6A
Result: Charge at 6A (minimum rate)
Grid Import: 4A
```

### With Battery

**Behavior:**
Graduated charging based on battery SOC with smart solar utilization:

1. **Below min_soc**: No charging (protect battery)
2. **Between min_soc and target_soc**: Use solar/export + minimum rate
   - Uses available solar/export to prevent grid export
   - Guarantees minimum charging rate
   - No battery discharge for EV
3. **At target_soc with solar**: Solar production rate
   - Battery at target and charging = excess solar available
   - Charge at solar rate
4. **Above target_soc**: Full speed (like Standard mode)
   - Battery well-charged
   - Battery discharge available for EV

**When to use:**
- Balance between charging speed and battery management
- Prefer solar charging when possible
- Want to prevent exporting solar to grid
- Acceptable to charge slowly during low solar periods

**Example Scenarios:**

*Scenario 1: Battery at 15% (below min 20%)*
```
Battery SOC: 15% (below min SOC)
Solar Production: 4000W = 17A @ 230V
Min Current: 6A
Grid Import: 0W (no import, no export)
Battery Power: 0W (protected, not discharging)
Result: Charge at max(17A, 6A) = 17A (acts like no-battery system)
```

*Scenario 2: Battery at 50% (between min 20% and target 80%)*
```
Battery SOC: 50% (between min and target)
Solar Production: 1380W = 6A @ 230V
Min Current: 6A
Grid Import: 0W (solar exactly matches minimum)
Battery Power: 0W (not charging, not discharging - all solar to EV)
Result: Charge at 6A (minimum rate from solar)
```

*Scenario 3: Battery at 80% (at target SOC)*
```
Battery SOC: 80% (at target)
Solar Production: 2300W = 10A @ 230V
Grid Import: 0W (no grid import)
Battery Power: 0W (not charging - all solar to EV)
Result: Charge at 10A (match solar production)
```

*Scenario 4: Battery at 85% (above target)*
```
Battery SOC: 85% (above target)
Battery Max Discharge: 5000W = 22A @ 230V
Grid Available: 10A
Solar: 0A (nighttime)
Result: Charge at 32A (battery discharge + grid)
Battery discharges to provide full speed charging
```

---

## Solar Only Mode

**Available for:** EVSE, Smart Plug

### Purpose
Pure solar charging - stricter than Solar Priority about using only solar power (no grid import, no battery discharge below target SOC).

> For a **smart plug** this mode is a binary on/off - see [Smart Plug Modes](#smart-plug-modes) for how the battery SOC band gates it. The sections below describe the EVSE's modulating behaviour.

### Without Battery

**Behavior:**
- Only charges when solar is available (exporting to grid)
- Uses export power for EV charging
- Zero grid import - stops charging if grid import would be required
- Stops charging when solar production drops below minimum current

**When to use:**
- Want 100% solar-powered charging
- Excess solar would otherwise export to grid
- Not time-sensitive
- Maximizing solar self-consumption

**Example:**
```
Scenario: Sunny afternoon
Solar Export: 12A available
Result: Charge at 12A (pure solar)

Scenario: Cloudy/Evening
Solar Export: 2A available
Min Current: 6A
Result: No charging (would require grid import)
```

### With Battery

**Behavior:**
- Requires battery at or above target SOC
- Only charges from solar production (uses power that would charge battery)
- Battery SOC gating:
  - **Below target_soc**: No charging (prioritize battery charging)
  - **At/above target_soc with solar**: Charge at solar rate

**When to use:**
- Battery is sufficiently charged
- Want to prevent grid export without using battery
- Maximize solar self-consumption
- Not time-sensitive

**Example Scenarios:**

*Scenario 1: Battery full, sunny day*
```
Battery SOC: 82% (above target 80%)
Solar Export: 10A
Battery Power: -2300W (still charging slowly)
Result: Charge at 10A (solar rate)
```

*Scenario 2: Battery below target*
```
Battery SOC: 70% (below target 80%)
Solar Export: 15A available
Result: No charging (prioritize battery charging)
```

---

## Excess Mode

**Available for:** EVSE, Smart Plug

### Purpose
Threshold-based charging that starts when excess export exceeds a configured threshold, preventing excessive solar export while managing battery capacity.

> For a **smart plug** this mode is a binary on/off - see [Smart Plug Modes](#smart-plug-modes) for how it is gated (battery near-full, or the site exporting). The sections below describe the EVSE's modulating behaviour.

### Without Battery

**Behavior:**
- Threshold-based charging that uses excess export above threshold
- Starts charging once `export_power >= threshold` - at the load's **minimum
  current**, even when the excess is smaller than that minimum
- Charging rate: `max(min_current, (export_power - threshold) / voltage)`

**Logic:**
```
If export_power >= threshold:
    charge_current = max(min_current, (export_power - threshold) / voltage)
Else:
    No charging
```

**The threshold starts the load; the excess only sizes it.** A car cannot be
charged below the EVSE's minimum current, so a permit cut to the size of the
momentary excess would be a permit the hardware cannot express - and gating the
start on it would leave the load off on exactly the site that needs it most: with
the inverter's **Battery Charge Control** holding export just under the limit,
the excess sits *at* the threshold and peaks only between register writes. The
minimum is therefore a floor for as long as the threshold is met, which is the
same threshold-hit engagement a smart plug in this mode has always had (its whole
rating overshoots the excess too). Above the minimum nothing changes - the rate
follows the excess.

**When to use:**
- Want to prevent excessive export to grid
- Don't want to charge from minimal solar (wait for significant excess)
- Prefer longer, more stable charging sessions
- Battery-less solar systems with variable production

**Example:**
```
Threshold: 13000W (56A @ 230V)
Current Export: 15000W (65A @ 230V)
Min Current: 6A
Excess: 15000W - 13000W = 2000W (8.7A @ 230V)
Result: Charge at max(6A, 8.7A) = 8.7A
```

### With Battery

Excess means the site can no longer absorb its own production anywhere else. A
battery is a second sink alongside grid export, so both are summed into a single
comparison - one number decides Excess for every load:

```
margin = (solar export + battery charge power + our Excess-tier load draws)
       - (export allowance + battery charge allowance)

Excess is on when  margin >= 0   - and the margin IS the excess pool, in watts
```

A sink contributes its allowance only while it can actually absorb:

| Sink | Allowance | Zeroed when |
| ---- | --------- | ----------- |
| Grid export | **Grid Export Limit − Excess Trigger Margin** | The site is off-grid - nothing can leave. (No limit configured = infinite allowance: the grid absorbs everything, so grid-side Excess never triggers.) |
| Battery charging | **Battery Max Charge Power** - or the lower rate the inverter's **Battery Charge Control** is actually enforcing; off-grid **less the Excess Trigger Margin** | No battery is configured, **or** SOC is at/above the **Battery Full SOC** |

The margin (default 500 W) exists because an inverter curtails slightly *under*
the export limit - a trigger exactly at the limit would never fire. Enter your
real physical/contract limit; the trigger takes care of itself. A battery's BMS
holds charging just under its limit the same way, so an off-grid site - where the
battery is the only sink - takes the same margin off the battery's allowance
instead: enter the battery's real maximum charge power. Grid-tied, the margin is
applied once, through the export limit.

**Only solar export counts.** The export in that sum is the site's own
*production* leaving the meter, so the battery's discharge is subtracted from
what the CT reads. `export − battery discharge` is `production − consumption` in
every case, which is why one subtraction covers every inverter work mode: a
battery serving the **house** has nothing at the meter to take away, a battery
**selling** to the grid is taken away in full, and a **charging or idle** battery
changes nothing at all. Without it, an inverter in a sell mode (Deye "Selling
First", a time-of-use slot with sell semantics) would push the meter past the
trigger on stored energy and start an Excess load on the house battery - charging
the car from the battery, at a loss. On a site whose work mode keeps the battery
off the meter (Zero-Export-to-CT and every equivalent self-consumption mode) this
changes nothing at all.

The full-battery rule matters: a full battery draws no charge power, so leaving
its rating in the allowance would make the trigger unreachable exactly when the
site is dumping the most energy. Zeroing it is the same treatment as a battery
that isn't there.

**A battery held below its rating** is the same rule one step short of full. When
an inverter's **Battery Charge Control** is armed and the charge advice has it
holding the charge register at, say, 6.5 kW of a 10 kW rating (the battery at its
ceiling), the missing
3.5 kW is not a place this site can put production either - so the allowance is
the rate the battery is *permitted* to take, not its plate rating. Counting the
plate would put the trigger 3.5 kW out of reach for as long as the hold lasts,
which is precisely when the site has surplus it cannot place and Excess loads are
what it has to put it into. Only actual enforcement narrows the allowance: a
battery that is merely *advised* a lower rate (the switch off, nothing written to
the inverter) really does still charge at its plate, and in a multi-inverter fleet
only the enforcing inverter's share narrows.

**Multiple batteries** (inverter entries): each battery's charge rating counts
toward the allowance only while *that* battery is below *its own* Full SOC -
one full battery drops out of the allowance while an empty sibling keeps
absorbing. The SOC the SOC-gated modes read (Solar Priority bands, plug
above-min/above-target) is the capacity-weighted fleet SOC, and the discharge
capacity offered to loads excludes any battery below the site minimum SOC,
however high the fleet average sits.

Zero counts as on, because it is the saturated case - export sitting at the
allowance *and* the battery pulling its maximum charge rate is precisely "nothing
more can be absorbed". A margin of zero is a pool of zero amps, and a modulating
load (EVSE, power station) still starts - at its **minimum**, on the strength of
the verdict alone, the same floor the batteryless threshold above describes. The
pool only sizes the rate above that minimum.

A site with no allowance at all therefore sits exactly at the trigger: off-grid
with a full battery. That is correct - a full battery cannot take another watt,
and an off-grid inverter in that state is curtailing. The loads that read the
plain verdict run there: the hot water tank's boost setpoint, a plug on its
near-full trigger, a modulating load at its minimum. It self-corrects rather than
self-limits - if production cannot cover them the battery discharges, SOC leaves
"full", its charge allowance returns and the verdict clears.

**Why a battery below its maximum blocks Excess.** If the battery still has
charge headroom, that surplus belongs in the battery, not in an opportunistic
load. On an ideal hybrid inverter the two are equivalent - the battery takes
everything first, so export only appears once it is saturated - but on real sites
export and an unsaturated battery do coexist (export-limit curtailment, SOC
tapering, AC-coupled inverters), and this is what stops a load from stealing
charge the battery wanted.

**Hysteresis.** Once Excess engages, `capacity` drops by 500 W until it
disengages, so a load doesn't chatter at the trigger point.

**Excess-tier draws are added back.** The consumption of our loads at the
Excess tier - Excess-mode chargers, plugs and stations, and a tank while it
boosts - is restored before the comparison, so a load already running on excess
does not disqualify itself by consuming the surplus that started it. A load
ranked *above* Excess (Standard, Continuous, Solar Priority, Solar Only) is not
restored: it is served first, so what it draws is production the site has
already placed, not surplus. A Solar Priority car taking 2.2 kW of a 1.2 kW
surplus leaves the Excess tier nothing, and the verdict says so - before 2.1.6
it counted the car's draw as surplus and boosted a tank from an empty battery. Grid-tied the feedback loop does this by
adding the draws back into export, which makes the margin equal *production minus
household* - invariant to our loads, and invariant to whether the inverter serves
them by cutting export or by throttling battery charging. In meter terms a load
drawing *P* keeps running until the meter reads `allowance - 500 W - P`.

Off-grid there is no grid reading to add them back to, so the margin adds the
draws itself. That turns a running load into a **probe**: a curtailing inverter
ramps up to serve it, and the margin settles at the site's true surplus, which is
otherwise invisible - an off-grid inverter never reports the headroom it isn't
using. A 2 kW load on an array with 3 kW curtailed lifts the margin to 2 kW; on an
array with only 1 kW spare it settles at 1 kW, the amount that was genuinely free.

No SOC floor guards this, and none is needed. A **discharging** battery
contributes nothing to the absorbed side - and grid-tied its discharge comes off
the export term as well (see *Only solar export counts* above) - so the moment a
load pushes the battery past charging and into discharge, the margin collapses
and Excess clears on its own. While the margin does hold, the worst a load can do is make the battery
charge more slowly - it can never drain it. Beyond the full-battery rule, SOC
plays no part in the Excess decision on any site.

A **smart plug** in Excess mode has one extra trigger: it also turns on at/above
the Battery Full SOC even with no export at all - while the sun has produced at
least 100 W in the last 15 minutes, so a full battery after sunset is not run
down by it.

**Example Scenarios** (13000 W export allowance, 5000 W charge allowance):

*Scenario 1: Battery still charging, with headroom*
```
Battery SOC: 60%, charging at 2000W
Export at the CT: 13000W
absorbed = 13000 + 2000 = 15000W   capacity = 13000 + 5000 = 18000W
Result: No charging - the battery has 3000W of headroom, so this is not surplus
```

*Scenario 2: Both sinks saturated*
```
Battery SOC: 60%, charging at its full 5000W
Export at the CT: 13000W
absorbed = 18000W   capacity = 18000W   (equality counts)
Result: Charging starts
```

*Scenario 3: Battery full*
```
Battery SOC: 98% - absorbs nothing, so its allowance drops out
Export at the CT: 13600W
absorbed = 13600W   capacity = 13000W
Result: Charge on the 600W above the allowance
```

*Scenario 4: Off-grid, battery at maximum charge*
```
No grid CTs, so the export allowance is 0
Battery SOC: 90% (above the 80% target), charging at its full 5000W
margin = 5000 - 5000 = 0
Result: Excess triggers - previously impossible off-grid, where export is always 0
```

*Scenario 5: Off-grid, the load probes for curtailed production*
```
Array capable of 6000W but curtailed to 5000W by the battery's charge limit
A 2000W load starts; the inverter ramps to 6000W, so charging falls to 4000W
margin = 4000 (charge) + 2000 (our load) - 5000 = +1000W
Result: Stays on, and reports the 1000W that was genuinely spare. Without the
        add-back this would read -1000W and flip off, then on, every cycle
```

*Scenario 6: Off-grid, the load outruns production*
```
Production can no longer cover household + our 2000W load, so the battery is
discharging 1000W to help. Discharge counts as absorbing nothing.
margin = 0 (charge) + 2000 (our load) - 5000 = -3000W
Result: Excess clears - no SOC floor needed, the formula self-corrects
```

*Scenario 7: Grid-tied, the battery is selling to the grid*
```
Battery SOC: 98% - full, so its charge allowance drops out
Battery discharging 3000W, which leaves the site through the meter
Export at the CT: 14000W, of which only 11000W is the array's
absorbed = 14000 - 3000 = 11000W   capacity = 13000W
Result: No charging - stored energy is not surplus, whatever the meter reads.
        Counting it would start a load on the house battery
```

### Pacing an Excess load

By default an Excess load takes whatever the surplus gives it, as fast as it comes. With **Pace until sunset** ticked on a load's settings (Excess mode only - the charger, smart load and power station pages; not Solar Only or any other mode), the load spreads a planned amount of energy over the time left instead (GitHub issue 22).

It needs two optional sensors on the hub's *Battery and forecast policy* page:

| Hub setting | Meaning |
|-------------|---------|
| **Excess energy** | kWh (Wh or kWh sensor) the paced loads may still use before sunset, by default the hub's *Forecasts* part (switch on, field empty), or any other sensor. A negative value counts as 0 |
| **Sunset** | Timestamp sensor for when that excess energy has to be used by, for example the end of the day's solar production |

The cap applies to each paced load on its own: two paced loads each get the full rate, so together they can use the energy at twice the pace. The cap is the same for every site and every phase count:

```
cap (W)       = energy (kWh) x 1000 / max(hours until sunset, 1)
cap (A/phase) = cap (W) / (site voltage x the load's phases)
load ceiling  = min(what Excess allows, cap)
```

The cap is applied where every ceiling is read (`_source_limit` in `target_calculator.py`), per load, on top of the Excess pool - it only ever lowers what Excess would give.

**Minimum current.** A load cannot run below its minimum current, so a cap under it means off. An off load restarts only once the cap exceeds the minimum by 20 % (`PACE_START_MARGIN`); a load already drawing keeps running down to the minimum itself. A binary load (a smart load, whose minimum is its rating) follows the same rule against its rating.

```
Charger 6-16 A, 1 phase, 230 V; Excess surplus 8 A
Energy 3.45 kWh, 2 h to sunset -> cap 7.5 A    -> 7.5 A  (the cap binds)
Energy 3.17 kWh, 2 h to sunset -> cap 6.9 A    -> off    (an off load needs 7.2 A)
Energy 5.52 kWh, 2 h to sunset -> cap 12 A     -> 8 A    (the surplus binds)
Energy 1.73 kWh, 15 min to sunset -> 1 h counted -> 7.5 A
```

Without either sensor, with one unreadable for over a minute, or with the load's option off, nothing changes. A sensor that drops out for less than a minute holds its last reading. The hub's Status names an unreadable pacing sensor.

### Starting Excess early on the forecast

Excess normally starts when the battery is full (or taking all it may) and the site exports past its threshold. Until then the battery absorbs the sun and the Excess pool is empty. With **Early start on forecast excess** ticked on the hub's *Battery and forecast policy* page (off by default), the verdict can start earlier, because the day's sun will overfill the battery anyway. It uses the same *Excess energy* and *Sunset* sensors as pacing - without both it does nothing.

| Hub setting | Meaning |
|-------------|---------|
| **Early start on forecast excess** | The option, off by default |
| **Minimum SOC for early start** | The SOC from which it may start: the *minimum* SOC, the *target* SOC (default) or a *fixed value* |
| **Fixed SOC for early start** | The percentage for the fixed value (default 80 %) |

The forecast verdict is on while ALL of these hold:

```
the option is on
excess energy        > 0.2 kWh   (held while above 0.1 kWh)
battery SOC          >= the chosen SOC (minimum, target or fixed)   (no battery or no SOC: off)
both pacing sensors readable     (an unreadable one holds its last value for a minute, then it is off)
```

The minimum and the target are the values Load Juggler already works with, with the battery SOC hysteresis in them, so they need no second band. A fixed value is held down to 2 % below it (`FORECAST_SOC_HYSTERESIS`). The verdict is added to the usual one (`excess_available`, published on the hub), so every reader of it follows: tank boost (Freeze Protection, Normal and Solar Priority tanks, as with any Excess verdict - below the minimum SOC the tank still falls back to its away temperature), Excess chargers, smart loads and power stations, and Excess plugs.

**Power for the loads.** While the forecast verdict is on, the Excess pool is topped up with the solar the battery is absorbing right now, at most the paced rate:

```
top-up (W) = min(battery charge with our loads off, energy x 1000 / max(hours left, 1))
pool       = the usual Excess pool + top-up        (never more than the site places)
```

It is the same for every site and phase count: the top-up is spread over the phases like the battery's own charge. The per-load *Pace until sunset* option stays an additional per-load cap. A battery that is not charging has nothing to give, and with the energy at 0 or unreadable the pool is not topped up - the battery keeps what it needs.

```
Battery 85 % (target 80 %) charging at 3000 W, 3.45 kWh left, 2 h to sunset
-> paced rate 1725 W -> the Excess pool is 1725 W (7.5 A on one phase); the battery keeps 1275 W
Same, but 8 kWh left and 1 h -> paced rate 8000 W -> the pool is the 3000 W the battery takes
```

Solar Priority and Solar Only chargers, smart loads and stations are not changed by this hub option: they still wait for the battery to reach its target, unless the load has its own catch-up option (next section; `docs/design-decisions.md`).

### Catching up below the target SOC

Solar Only and Solar Priority loads wait for the battery to reach its target SOC (Solar Only gets nothing before it, Solar Priority only its minimum from the grid). If the day's planned energy is more than the load could use even running flat out, waiting only lets the battery overfill. Tick **Catch up when the sun would overfill the battery** on a charger's, smart load's or power station's settings page (off by default) and that load may start earlier. It is a per-load option and works on loads in Solar Only or Solar Priority; tanks follow the Excess verdict instead, and a plug in Solar Priority already runs above the minimum SOC. It uses the same *Excess energy* and *Sunset* sensors as pacing - without both it does nothing.

```
can't keep up  =  energy x 1000 / max(hours left, 1)  >=  max current x voltage x the load's phases   (W)
```

It starts when that holds with more than 0.2 kWh to use; once on it holds while the rate stays at or above 80 % of the load's maximum power and the energy above 0.1 kWh, so a planning value wobbling at the boundary does not start and stop the load. The state is kept per load.

**The SOC floor.** The load never starts below the SOC set for *Early start on forecast excess* (*Minimum SOC for early start*: minimum, target or fixed). With that hub option off, the floor is the minimum SOC - a Solar load never takes the battery below its reserve. Note that with the default source (the target) the floor is the target itself, so catch-up does nothing until the source is set to *minimum* or a *fixed value* below the target.

**Power for the load.** Below the target, a catching-up load takes the solar pool - the export plus the charge the battery is absorbing - capped at its maximum current. The battery's discharge is not added (below the target the battery is not surplus). Solar Priority keeps its minimum as the floor; Solar Only goes from 0 to the pool. A plug in Solar Only (all or nothing at its rating) catches up only while that pool covers its whole rating, so it never runs from the battery's stored energy. It works per phase like every other limit, so it is the same for one, two and three phases, symmetric and asymmetric inverters and off-grid sites; with no battery it does nothing. The per-load *Pace until sunset* option applies to Excess loads only, so it does not affect it.

```
16 A, 1 phase, 230 V = 3680 W maximum. Battery 60 % (target 80 %, minimum 20 %) charging at 3450 W
3.68 kWh left, 1 h to sunset -> 3680 W >= 3680 W -> Solar Only takes the 16 A the sun allows
3.0 kWh left -> 3000 W < 3680 W -> it can keep up, so it waits for 80 %
```

The decision is recorded in `docs/design-decisions.md` (2026-10-17): a narrow, opt-in exception to the 2026-09-09 decision.

### One phase instead of a pause

Every mode above gives a charger at least its minimum current or nothing. A three-phase charger that can switch phases (it answers `true` to the OCPP key `ConnectorSwitch3to1PhaseSupported`) gets a third answer: one phase. It works the same in every mode, because the rule only asks whether three phases or one reach the minimum:

```
three phases reach the minimum              -> three phases
three would pause it, one reaches it         -> one phase (its L1), at once
on one phase, three give >= 1 kW more, 5 min -> three phases, at the earliest 15 min after the last change
```

Three phases at the minimum give more than one phase at 16 A (6 A x 3 = 4.1 kW against 16 A x 1 = 3.7 kW at 230 V), so "more power" and "no pause" are the same rule. Back on one phase, three must give at least *Extra power needed to go back to three phases* (1 kW by default) more than one phase gets now: a charger allowed 20 A on one phase (4.6 kW) stays there rather than stopping to switch for a few hundred watts. One phase sits on the site phase the charger's L1 is wired to; what three would get is worked out every cycle from the pools left after the loads ranked ahead of it, the same way its permit is.

```
20 A breaker, house 2 / 16 / 1 A on A / B / C, charger 6-16 A three-phase
three phases: B leaves 4 A < 6 A -> it would pause
one phase on A: 18 A free -> 16 A, 3.7 kW
house on B drops to 2 A -> three could take 16 A each, 11 kW against 3.7 kW -> back to three 15 min after the switch
```

No car puts it back on three phases for the next session; Dynamic Control off or a car not charging keeps the count as it is. Per charger, the *Phase Switching* select sets it: *Auto* (the default) as described, *Three phases* to never switch, *One phase* to always charge on one phase. The *Last Switch to One Phase* sensor shows when it last went to one phase (unknown: never) and how many times.

---

## Hot Water Tank Modes

**Available for:** Hot Water Tank

A hot water tank is a binary (on/off) load driven through a Home Assistant `climate` entity - for example a [Generic Thermostat](https://www.home-assistant.io/integrations/generic_thermostat/) - or a `water_heater` entity. That entity owns all temperature regulation (hysteresis, minimum cycle duration, the temperature sensor). Load Juggler only decides **when** heating is allowed and **which target temperature** to write.

### Setpoints

The tank has three target temperatures, set on its three number sliders - the only place they are set. The sliders are bounded by the thermostat's own minimum and maximum temperature, and move into that range if it changes; until the thermostat reports one they run from 10 to 90 °C. A new tank starts them at 30, 45 and 65 °C, moved into the thermostat's range:

| Setpoint | Typical use |
| -------- | ----------- |
| **Away** | Minimal / frost-protection temperature |
| **Normal** | Everyday baseline temperature |
| **Boost** | High temperature, used when surplus energy is available |

### Modes

The operating mode decides which setpoint the tank targets, based on conditions:

| Mode | Target setpoint | Power source |
| ---- | --------------- | ------------ |
| **Freeze Protection** | `Away`, raised to `Boost` when there is surplus - the hub reports **Excess** (see [Excess Mode](#excess-mode)), or the home battery is above its target SOC | Any source (Continuous urgency at the floor, Excess urgency while boosting) |
| **Normal** | `Normal`, raised to `Boost` on the same surplus test | Any source (Continuous urgency at the floor, Excess urgency while boosting) |
| **Solar Priority** | `Away` below the battery minimum SOC, `Normal` up to the battery target SOC, `Boost` at/above the target SOC | Solar surplus, with a grid-backed minimum below target SOC (Solar Priority urgency) |

### How It Works

- Load Juggler reads the climate entity's `hvac_action`. When the thermostat reports `idle` (water already at temperature), the tank frees its reserved power for other loads. A `water_heater` entity has no standard way of reporting whether it is heating, so there the tank's power sensor decides: above 10 W it is heating, below it the water is hot and the power is freed. Without a power sensor, the device's own status decides where its integration publishes one - a MELCloud heat pump's `status`: `heat_water` (or a legionella cycle) is heating, `idle`, `standby`, or heating or cooling the house is not, so an idle heat pump holds no power. Without either, a water heater is taken as heating, at the tank's *Heating element power*, while the tank is colder than the water heater's own target, and as satisfied once it is not.
- When heating is allowed, Load Juggler sets the climate entity to `heat` and writes the resolved setpoint. When it is not, a tank already at the temperature its mode keeps - `Away` in Freeze Protection and below the battery minimum SOC, `Normal` otherwise - is set to that temperature and left in `heat`: it draws nothing there either way. Only a tank colder than that, or one whose temperature is unknown, is set to `off`. A water heater is gated by its target temperature alone: the resolved setpoint while heating is allowed, the mode's temperature while it waits at it, its lowest target otherwise, so a tank colder than that still heats. It is never switched off - on some integrations that powers down a whole heat pump, space heating included - and its operation mode is never changed. The target is written only when it differs from the one already set, since a water heater is often a cloud device that limits how often it can be written.
- **A target the device does not keep:** some devices hold a limit of their own below the one they publish - a heat pump asked for 60 °C may keep 55 °C. When the device answers a setpoint with the same lower temperature on three separate readings, each at least five minutes after the setpoint was asked and five minutes after the reading before, Load Juggler lowers that setpoint's slider to the device's value (in whole degrees), together with any lower setpoint that sat above it so `Away` ≤ `Normal` ≤ `Boost` still holds, and shows a notification. It then stops asking for a temperature the device will not hold. A readback that only lags behind a new setpoint - a cloud device still showing the old one at its next poll - or a higher value is not a limit. To get the higher temperature back, raise the device's own limit (for example its maximum hot water temperature) first, then the slider.
- To the power-distribution engine the tank behaves like a smart load - a fixed-power binary draw - so it competes for power with EVSEs and smart plugs by mode urgency, then priority. Freeze Protection and Normal compete at **Continuous** urgency (must-run); Solar Priority competes at **Solar Priority** urgency, so it yields to must-run loads but still outranks Solar Only / Excess loads.
- **Surplus demotion:** whichever mode is selected, a tank aiming at its `Boost` setpoint drops to the **Excess** urgency tier for as long as it is boosting. Heating past the temperature the mode actually asks for is opportunistic, so it must not outrank must-run loads. The cold-tank promotion takes precedence: a Solar Priority tank below its Normal temperature keeps tier 1 even while boosting.
- Every tank mode always keeps heating *permitted* - the mode moves the target temperature, and the grid may cover the floor. A tank is only starved of power by contention (its tier losing out), never by its mode.
- **The setpoint holds:** once the target changes it stays for the tank's **Minimum off time** before it may change again, and leaving `Boost` first waits out the **Solar/Excess grace period** - the verdict returning inside it starts the wait over, as for any solar load riding a dip. Only the drop to `Away` at the battery minimum SOC acts at once. A verdict sitting at its edge used to flip the thermostat between `Normal` and `Boost` every few seconds. While the boost rides a dip, the surplus it was heating on is gone, so the tank waits at `Normal` (`Away` in Freeze Protection) and boosts again when the surplus returns: leaving `Boost` goes straight to `Normal`, never through `off` or the lowest target.
- **What counts as surplus:** the hub's single Excess verdict - grid export plus battery charging measured against what the site is allowed to absorb, hysteresis band included. The tank reads the same verdict an Excess-mode EVSE or plug triggers on, so "there is real surplus" is defined in exactly one place. See [Excess Mode](#excess-mode) for the comparison, including the managed-draw add-back that keeps a boosting tank from disqualifying itself.
- On an **off-grid** system there is no grid export, so the export allowance is zero and Excess is decided entirely by the battery - it triggers once the battery is charging at its maximum rate. The battery-above-target clause still lifts the boost as well, and the Solar Priority SOC bands work unchanged.
- On a **no-battery grid-tied** system every SOC clause drops out: Freeze Protection and Normal become purely export-driven (the battery term is zero on both sides of the Excess comparison), and Solar Priority has no band to follow - it stays at `Normal` and never boosts.

### Example Scenarios

*Scenario 1: Normal mode, sunny afternoon, battery full*
```
Mode: Normal | Battery SOC: 90% (target 80%)
Result: Target = Boost - the full battery signals surplus energy
```

*Scenario 2: Solar Priority, battery still charging*
```
Mode: Solar Priority | Battery SOC: 55% (min 20%, target 80%)
Result: Target = Normal - heat to the baseline, from solar surplus only
```

*Scenario 3: Solar Priority, battery depleted*
```
Mode: Solar Priority | Battery SOC: 15% (min 20%)
Result: Target = Away - frost protection only; let solar refill the battery first
```

---

## Power Station Modes

**Available for:** Portable Power Station

A portable power station (EcoFlow Delta and similar, via a local integration such
as [ha-ef-ble](https://github.com/rabits/ha-ef-ble)) is a battery you can charge
at a commandable rate. To the engine it is an EVSE without the OCPP: it modulates,
so it uses the **same four modes and the same behaviors** - see [Excess
Mode](#excess-mode), which is the default and the point of the device type.

### Two knobs, two jobs

| Knob | Entity | What Load Juggler does with it |
| ---- | ------ | ------------------------------ |
| **AC charging speed** | `number`, W | The engine's allocation, floored to the device's 100 W step |
| **Backup reserve** | `number`, % | The on/off gate - see below |

The charge-rate knob has no zero: a station with a 200 W minimum cannot be told
"don't charge". What stops it is the **backup reserve**. In the station's
self-powered mode the reserve is both the SOC it grid-charges *up to* and the
floor it discharges *down to*, so dropping it below the current battery level
stops the wall draw completely - and the station then spends what it stored on its
own loads until it reaches that floor.

So the reserve is resolved every command cycle, like a hot water tank's setpoint:

| State | Reserve written | Effect |
| ----- | --------------- | ------ |
| Nothing to absorb | **Normal Reserve** (default 30%) | Draws nothing; discharges into its own loads down to 30% |
| Engine allocated ≥ the minimum charge power | The station's own **Max Charge Limit** | Accepts the charge, at the allocated rate |
| **Storm Reserve** switch on | **Storm Reserve** (default 80%) | Charges from any source at full rate and holds it |

The reserve is never raised above the station's own Max Charge Limit - that is
your battery-health cap, read and respected rather than overwritten. Storm reserve
overrides the operating mode (the station competes as a must-run load while it is
on), because a backup reserve that may only be filled from surplus is not a
reserve.

### Pass-through is not this load's draw

Whatever is plugged into the station passes through to its outputs. That
consumption is ordinary household load, not something Load Juggler controls, so
only the *charging* component counts as the station's managed draw:
`AC input power − AC output power`. Counting the whole wall draw would let the
feedback loop add the pass-through back as available surplus. Without those two
sensors configured the commanded speed is used instead.

### Charge bounds are configured, not read

Minimum and Maximum Charge Power are set during configuration and adjustable as
sliders afterwards. They are deliberately *not* read from the device: a station
whose hardware accepts 2400 W can be held to less. The minimum matters more than
it sounds - an allocation below it cannot be expressed at all, so it is the floor
the station charges at for as long as its mode says charge (in Excess mode, for as
long as the verdict holds, however small the momentary surplus). Only when the
mode itself says stop does the reserve drop instead of a rate being written.

### How It Works

- Once the station reaches its Max Charge Limit it reports as inactive, and the
  engine hands its allocated power to other loads.
- These integrations typically talk **Bluetooth LE, one connection at a time**, so
  opening the vendor's phone app silently takes control away from Home Assistant.
  A station whose charge-speed entity goes unavailable is treated as unavailable
  rather than continuing to be allocated power it cannot accept.
- Writes are deadbanded to one device step (100 W), so a jittering allocation
  doesn't spam the BLE link with values the device would round to what it already has.
- The station is a **load, not a sink**: unlike the home battery in
  [Excess Mode](#excess-mode), its charging is ours to command, so it competes for
  the excess pool rather than contributing to the absorption allowance.

### Example Scenarios

*Scenario 1: Excess mode, clipping inverter*
```
Mode: Excess | Margin: 900W | Min/Max charge power: 200/2400W
Result: Charge at 900W (floored to 900), reserve raised to the 90% charge limit
```

*Scenario 2: Excess mode, margin smaller than the minimum*
```
Mode: Excess | Margin: 150W (below the 200W minimum)
Result: Charge at 200W - the verdict is what starts the station, and 200 W is the
        smallest rate it can express, so the minimum is the floor
```

*Scenario 3: Excess mode, no verdict*
```
Mode: Excess | Margin: -900W (the site can still place its production)
Result: Not charging - reserve dropped to 30%, wall draw goes to zero, and the
        station runs its own loads from its battery
```

*Scenario 4: Storm reserve*
```
Storm Reserve switch: on | Storm level: 80%
Result: Reserve 80%, charge speed at maximum, competing as a must-run load
        regardless of the selected mode
```

### Automating the Storm Reserve

The Storm Reserve switch is deliberately a plain switch, so *when* to hold a
reserve is your decision rather than something baked into the integration. The
natural trigger is a severe-weather warning, which is issued precisely because
disruption is expected - a better predictor of an outage than any forecast
condition or gust threshold.

Be aware what you are automating: the switch forces the station to charge from
whatever source is available, at full rate, until it reaches the storm level. A
trigger-happy automation costs real grid import, which is the argument for
warning-based triggers over "the forecast mentions thunder".

**Official warnings (recommended).** In the EU, [MeteoAlarm](https://www.home-assistant.io/integrations/meteoalarm/)
covers most countries but is YAML-configured. Where a national integration exists
it is usually both UI-configurable and more detailed - for Slovenia,
the ARSO integration
exposes a warning binary sensor whose `najvisja_stopnja` attribute is the highest
active warning level (1 minor → 4 extreme):

```yaml
alias: Storm reserve follows weather warnings
triggers:
  - trigger: numeric_state
    entity_id: binary_sensor.arso_opozorila_<location>_aktivno_opozorilo
    attribute: najvisja_stopnja
    above: 2
    id: arm
  - trigger: numeric_state
    entity_id: binary_sensor.arso_opozorila_<location>_aktivno_opozorilo
    attribute: najvisja_stopnja
    below: 3
    for: "02:00:00"
    id: stand_down
actions:
  - action: "switch.turn_{{ 'on' if trigger.id == 'arm' else 'off' }}"
    target:
      entity_id: switch.<station_name>_storm_reserve
mode: single
```

Level 3 (orange/severe) is roughly where outage risk becomes real; level 2 fires
often enough that you would be grid-charging on most summer afternoons. The
two-hour `for:` on stand-down matters - warnings flap at their edges, and each
flip swings the station between full-rate charging and idling.

**Forecast-based, without a warnings integration.** Forecasts are no longer
attributes, so scanning them means calling
[`weather.get_forecasts`](https://www.home-assistant.io/actions/weather.get_forecasts/)
and reading its response. Put that in a trigger-based template binary sensor and
point the automation above at it:

```yaml
template:
  - trigger:
      - trigger: time_pattern
        minutes: "/30"
      - trigger: homeassistant
        event: start
    action:
      - action: weather.get_forecasts
        target:
          entity_id: weather.forecast_home      # or weather.openmeteo
        data:
          type: hourly
        response_variable: fc
    binary_sensor:
      - name: Storm expected
        state: >
          {% set f = fc['weather.forecast_home'].forecast[:8] %}
          {% set stormy = f | selectattr('condition', 'in',
                              ['lightning', 'lightning-rainy']) | list %}
          {% set g = f | selectattr('wind_gust_speed', 'defined')
                       | map(attribute='wind_gust_speed') | list %}
          {{ stormy | count > 0 or (g and g | max > 70) }}
```

Check what your provider actually returns before trusting the gust test - call
`weather.get_forecasts` in Developer Tools → Actions and read the response.
`wind_gust_speed` is missing from some providers' hourly forecasts, and the
`defined` guard then silently leaves you with condition-matching only. Gusts are
in km/h.

Eight hours of lookahead is generous: filling from the normal reserve to the storm
level is well under an hour at full charge rate. The longer window mainly buys a
chance to fill from surplus before falling back to the grid.

Prefer keeping this in an **automation** rather than a template sensor if you want
to stay UI-managed - trigger-based template sensors cannot be created through
Helpers, but an automation can hold the same trigger, action and template
condition, and lives in Home Assistant's own storage.

---

## SG Ready Heat Pump

**Available for:** a heat pump with SG Ready inputs, switched by two relays (a Shelly with two relays does it)

An SG Ready heat pump has four operating states, chosen by two potential-free contacts. The pump's own controller decides what each state does.

| State | Relay 1 | Relay 2 | Meaning |
|---|---|---|---|
| 1 Block | closed | open | utility lockout, the pump is off |
| 2 Normal | open | open | regular, energy-efficient operation |
| 3 Recommended | open | closed | run harder; a recommendation, the draw is the pump's choice |
| 4 Force | closed | closed | run-up command, as hard as it safely can |

With both relays open the pump is in Normal, so a relay that loses power or Home Assistant falls back to Normal. Unloading the entry, a relay that is unavailable and a restart of Home Assistant all leave the pump in Normal.

### No operating mode

The device has no mode of its own. Its state follows the site, first match wins:

| Order | Condition | State |
|---|---|---|
| 1 | The overload reaches this device | Block |
| 2 | Actual excess - the Excess verdict, and the allocation grants the pump its extra power | Force |
| 3 | The early start on forecast excess says it should already run (the hub's *Early start on forecast excess* is on) | Recommended (predicted excess) |
| 4 | The battery is above its target SOC | Recommended (battery above target) |
| 5 | Otherwise | Normal |

A site without a battery never meets rows 3 and 4 by the battery: it goes Normal, then Force on excess, with nothing between. The device's **State** sensor shows the reason in brackets, so the two Recommended causes can be told apart, and carries the number of Blocks in the last 24 hours and the minutes left in the current state.

The pump competes like an Excess load: its *Extra power above Normal* is what the early start, the Excess pool and circuit groups count for it. Its draw in Normal is part of the household and is never counted as a managed load. With the optional power sensor, the reading while the pump is in Normal is taken as its Normal draw, and only what it draws above that in Recommended and Force counts.

### Block, and its limits

Block is a last resort. It is reached only when the shortage - the household over the breaker or the maximum import power with every managed load already off - actually gets to this device in the priority order: the chargers and other loads are cut first, as ever, and with several heat pumps the lowest priority is blocked first. A site without a grid limit to judge by (off-grid) never overloads the pump.

The standard puts timing limits on the sender, and Load Juggler enforces them (settings per device):

| Setting | Default | Meaning |
|---|---|---|
| Minimum time per state | 10 min | a state stays at least this long, and so is re-entered no sooner than this after it ended; applied to all four states |
| Maximum block time | 120 min | one Block lasts at most this long |
| Maximum blocks per day | 3 | counted over a rolling 24 hours, not the calendar day |

A Block is released only when the grid headroom covers the pump's Normal draw (its last measured one, or the extra power setting without a sensor) plus the hub's *Excess trigger margin* (the margin the integration keeps below a limit), so the pump does not come back and push the house straight over the limit again. When the allowance is used up (3 Blocks in the rolling 24 hours, or a Block at its maximum time) the pump goes to Normal and is never blocked again until the allowance returns; a warning is logged and the State sensor says so, because the overload then goes unanswered and the other loads and the site's own limits have to handle it.

The two limits act at different speeds. A **breaker overload** (the household over the breaker's rating, less the power buffer, with every managed load already off) matters within seconds: a Slovenian meter or breaker tolerates more than 110 % of its rating for only about 90 seconds. The pump is blocked after a 10-second noise filter, on top of the input smoothing, and does not wait for the minimum time of the state it interrupts (the Block itself then lasts at least that long). The **max import power** limit (the tariff's 15-minute block) blocks the pump only after the household has been over it for 2 continuous minutes, and then does wait for the state's minimum time.

---

## Configuration Parameters

### Hub-Level Configuration

| Parameter | Description | Default | Used By |
|-----------|-------------|---------|---------|
| **Main Breaker Rating** | Maximum current per phase (A) | 25A | All modes |
| **Phase Voltage** | Voltage per phase (V) | 230V | All modes |
| **Max Import Power** | Maximum grid import power (W) | - | All modes |
| **Grid Export Limit** | The site's physical/contract export ceiling (W); empty = no limit, 0 = zero export | empty | Excess mode (trigger = limit − margin), battery charge advice |
| **Excess Trigger Margin** | How far below the export limit Excess engages (W) | 500W | Excess mode |
| **Battery SOC Min** | Minimum battery SOC for charging (%) | 20% | All modes (with battery) |
| **Battery SOC Target** | Target battery SOC (%) | 80% | Solar Priority, Solar Only |
| **Battery SOC Hysteresis** | SOC hysteresis to prevent oscillation (%) | 3% | Solar Priority, Solar Only |
| **Battery Full SOC** | SOC at/above which the battery counts as full (%) | 97% | Excess mode - zeroes the battery's absorption capacity; also the Smart Plug on-trigger |
| **Excess energy / Sunset** | Optional sensors that pace the loads which tick *Pace until sunset* (kWh to use, and when) | - | Excess mode, per load |
| **Early start on forecast excess** | Starts the Excess verdict before the battery is full on the Excess energy sensor, from the chosen SOC (minimum, target or fixed) | Off | Everything that follows the Excess verdict |
| **Battery Max Charge Power** | Maximum battery charging power (W) | 5000W | Excess mode (the battery's share of the absorption capacity) |
| **Battery Max Discharge Power** | Maximum battery discharge power (W) | 5000W | Standard, Solar Priority |
| **Power Buffer** | Safety buffer in Standard mode (W) | 0W | Standard mode |
| **Allow Grid Charging** | Enable/disable grid import | ON | Standard, Solar Priority |
| **Distribution Mode** | How to allocate between loads | Priority | Multi-load |
| **Circuit Group Limit** | Max current per phase for a group of loads (A) | - | Multi-load |

### Off-Grid Sites

All operating modes work on off-grid sites (no grid CT entities configured). The system treats grid current as 0A and derives solar production from inverter output. With no grid, the output is everything the site draws from the inverter, so on either wiring:
- **solar = inverter output - battery power**
- With a battery configured but no battery power sensor, nothing splits the two, and solar production reads unknown
- With no battery at all, solar = inverter output

Standard and Solar Priority modes work identically - the grid portion of available power is simply 0. Solar Only and Excess modes rely on solar production, which is derived from inverter output sensors instead of grid export. With no battery, the loads get the sun less the house. Where nothing measures the spare sun (inverter output sensors alone, or a solar sensor alone), a waiting load is started by trying its minimum and keeps it only if production follows; each failed try in a row doubles the wait before the next, up to 30 minutes, and the load's *Charging Status* shows the next try, for example *Insufficient Solar (no spare sun on 3 tries, next try 14:32)*.

### Load-Level Configuration

| Parameter | Description | Default |
|-----------|-------------|---------|
| **Operating Mode** | Per-load operating mode | Standard (EVSE) / Continuous (Plug) |
| **Min Current** | Minimum charge rate (A) | 6A |
| **Max Current** | Maximum charge rate (A) | 16A |
| **Load Priority** | Priority for distribution (1-10, lower=higher) | 1 |
| **Update Frequency** | How often to recalculate (seconds) | 15s |
| **Charge Pause Duration** | Min time before restarting (minutes) | 3 |
| **Pace until sunset** | Hold an Excess-mode load to the hub's excess energy over the hours left until sunset | Off |
| **Catch up when the sun would overfill the battery** | Let a Solar Only / Solar Priority load start below the target SOC when its maximum power could not otherwise keep up with the excess energy | Off |

---

## Practical Use Cases

### Scenario 1: No Battery, Maximum Solar Self-Consumption
**Setup:** Solar system without battery, want to use excess solar for EV

**Recommended Settings:**
- **Operating Mode**: Solar Priority
- **Why**: Uses available solar/export with minimum rate guarantee
- **Behavior**: Charges faster when sunny, minimum rate when cloudy

### Scenario 2: Battery System, Protect Home Battery
**Setup:** Battery system, prioritize home battery over EV

**Recommended Settings:**
- **Operating Mode**: Solar Only or Solar Priority
- **Battery SOC Min**: 30%
- **Battery SOC Target**: 80%
- **Why**: Solar Only won't charge EV until battery is satisfied; Solar Priority provides minimum charging

### Scenario 3: Large Solar System, Prevent Excessive Export
**Setup:** Large solar array, significant daily export

**Recommended Settings:**
- **Operating Mode**: Excess
- **Excess Threshold**: 10000W
- **Why**: Only charges when significant excess available, stable charging sessions

### Scenario 4: Two Chargers, One Priority Vehicle
**Setup:** Two chargers, one for main vehicle, one for guest

**Recommended Settings:**
- **Distribution Mode**: Priority
- **Main Charger Priority**: 1
- **Guest Charger Priority**: 2
- **Why**: Main vehicle gets priority, guest gets remainder

### Scenario 5: Mixed Loads - Daily Driver + Pool Heater
**Setup:** EV charger for daily commute, smart plug for pool heater

**Recommended Settings:**
- **EV Operating Mode**: Standard (morning), Solar Priority (daytime)
- **Pool Heater Operating Mode**: Solar Only
- **Distribution Mode**: Priority (EV priority 1, heater priority 2)
- **Why**: Car charges fast when needed, pool heater only uses surplus solar

### Scenario 6: Maximum Speed, Don't Care About Solar
**Setup:** Need fastest possible charging

**Recommended Settings:**
- **Operating Mode**: Standard
- **Why**: Uses all available power sources without limitations

---

## Battery SOC Management

### Hysteresis Explained

Hysteresis prevents rapid switching on/off when battery SOC hovers around thresholds.

**Example with target_soc = 80%, hysteresis = 3%:**
```
Rising:
  75% -> 78% -> 80% -> (triggers "above target")

Falling (once above):
  80% -> 78% -> 77% -> (still "above target")
  77% -> 75% -> (drops below 77% = target - hysteresis)
  Now "below target"
```

**Benefits:**
- Prevents charging oscillation
- Reduces wear on equipment
- More stable charging sessions

---

## Troubleshooting

### Solar Priority Charging Above Minimum

**Symptom:** Solar Priority is charging faster than minimum rate
**Cause:** Solar/export power available
**Solution:** This is correct behavior! Solar Priority uses available solar to prevent grid export

### Solar Priority Not Using Solar

**Symptom:** Solar exporting but Solar Priority charges at minimum
**Check:**
- Is battery below target SOC? (Battery gets priority)
- Is "Allow Grid Charging" disabled? (May limit calculation)
- Check logs for actual current calculation

### Solar Only Not Charging

**With Battery:**
- **Check:** Battery SOC - must be at or above target
- **Check:** Is solar actually producing? (battery charging or exporting?)

**Without Battery:**
- **Check:** Is solar exporting to grid?
- **Check:** Is export > minimum current threshold?

**Below the target with catch-up ticked:** needs both pacing sensors, a planned rate (energy x 1000 / hours left) at or above the load's maximum power, and a SOC at or above the early-Excess floor (the target by default - set *Minimum SOC for early start* to *minimum* or a fixed value below the target).

### Excess Mode Not Starting

**Check:**
- Export power vs. configured threshold
- With battery: Is threshold adjusted for battery charging?

### Hub Status Shows "Grid sensors unavailable"

**Cause:** Configured grid CT sensors are returning `unavailable` or `unknown` state.
**Behavior:** The system holds the last known reading for up to 60 seconds. After 60s, all chargers fall to minimum current as a safety measure. Recovery is automatic when sensors come back.

### Hub Status Shows "No power measurement"

**Cause:** No grid CTs, no inverter output entities, and no solar entity are configured. The system has no way to measure power flow.
**Solution:** Configure at least one power measurement source - grid CT entities, inverter output entities, or a solar production entity.

---

## Best Practices

1. **Start with Standard mode** to verify basic operation
2. **Set realistic battery SOC limits** - don't set min too high
3. **Use Power Buffer** in Standard mode if experiencing frequent stops
4. **Monitor for a full day** before adjusting thresholds
5. **Solar Priority** is usually the best general-purpose mode for solar systems
6. **Distribution mode** depends on your specific multi-load needs
7. **Update frequency** of 15s is a good balance between responsiveness and stability
