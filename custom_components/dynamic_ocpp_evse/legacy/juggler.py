"""Load Juggler 2.x's settings shapes (3.0.0): the migration chain every 2.x entry went through, kept for the
import of the old dynamic_ocpp_evse entries, and the one step from the 2.12 shape to 3.0's."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .. import (  # the package root's own helpers and constants, as the chain used them there
    CONF_CHARGE_PAUSE_DURATION,
    CONF_DEVICE_TYPE,
    CONF_EXCESS_EXPORT_THRESHOLD,
    CONF_EXCESS_TRIGGER_MARGIN,
    CONF_GRID_EXPORT_LIMIT,
    CONF_GRID_EXPORT_LIMIT_PER_PHASE,
    CONF_HUB_ENTRY_ID,
    CONF_INVERTER_FEATURES,
    CONF_LOAD_PRIORITY,
    CONF_MAIN_BREAKER_RATING,
    CONF_PHASE_A_CURRENT_ENTITY_ID,
    CONF_PHASE_B_CURRENT_ENTITY_ID,
    CONF_PHASE_C_CURRENT_ENTITY_ID,
    DEFAULT_CHARGE_CONTROL_DEADBAND_W,
    DEFAULT_EXCESS_EXPORT_THRESHOLD,
    DEFAULT_EXCESS_TRIGGER_MARGIN,
    DEVICE_TYPE_PLUG,
    ENTRY_TYPE,
    ENTRY_TYPE_HUB,
    ENTRY_TYPE_INVERTER,
    ENTRY_TYPE_LOAD,
    LEGACY_FORECAST_HUB_KEYS,
    LEGACY_FORECAST_INVERTER_KEYS,
    LEGACY_WIRING_TOPOLOGY,
    MIGRATE_PLUG_SOLAR_ONLY_FLAG,
    _LEGACY_CONF_CHARGER_PRIORITY,
    _LEGACY_CONF_CHARGE_CONTROL_DEADBAND,
    _LEGACY_ENTRY_TYPE_CHARGER,
    _seed_v2_options,
    get_entry_value,
    infer_inverter_features,
    legacy_topology_to_input,
    strip_unfeatured_inverter_options,
    unuse_repeated_legs,
)
from ..const import DEFAULT_MAIN_BREAKER_RATING

_LOGGER = logging.getLogger(__name__)

_CT_KEYS = (CONF_PHASE_A_CURRENT_ENTITY_ID, CONF_PHASE_B_CURRENT_ENTITY_ID, CONF_PHASE_C_CURRENT_ENTITY_ID)


async def async_upgrade(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Load Juggler 2.x's migration chain, unchanged (moved here in 3.0.0): any 2.x entry to the 2.12 shape, in
    place through async_update_entry - the import runs it on the old domain's entries."""
    _LOGGER.info("Migrating from version %s.%s",
                 entry.version,
                 getattr(entry, 'minor_version', 0))

    if entry.version < 2:
        # Migrate from V1 (single config) to V2 (hub + load architecture)
        new_data = dict(entry.data)
        
        # Mark this as a hub entry (legacy entries become hubs)
        new_data[ENTRY_TYPE] = ENTRY_TYPE_HUB
        
        # Update the config entry with new version
        options = dict(entry.options)
        _seed_v2_options(options, new_data)

        hass.config_entries.async_update_entry(
            entry,
            data=new_data,
            options=options,
            version=2,
            minor_version=2
        )

        _LOGGER.info(
            "Migration to version 2.2 successful. Legacy entry converted to hub. "
            "You will need to add loads separately after migration."
        )
        # No return: async_update_entry mutates the entry in place, so the
        # minor-version steps below see 2.2 and run in this same pass.

    # Handle minor version updates if version is already 2
    if entry.version == 2 and getattr(entry, 'minor_version', 0) < 1:
        options = dict(entry.options)
        _seed_v2_options(options, entry.data)

        hass.config_entries.async_update_entry(
            entry,
            options=options,
            minor_version=1
        )
        _LOGGER.info("Updated minor version to 1 and seeded options")

    # Migrate 2.1 → 2.2: convert charge_pause_duration from seconds to minutes
    if entry.version == 2 and getattr(entry, 'minor_version', 0) < 2:
        options = dict(entry.options)
        old_pause = options.get(CONF_CHARGE_PAUSE_DURATION)
        if old_pause is not None and old_pause > 10:
            # Value is in seconds (old format) - convert to minutes
            new_pause = max(1, round(old_pause / 60))
            options[CONF_CHARGE_PAUSE_DURATION] = new_pause
            _LOGGER.info("Migrated charge_pause_duration from %ds to %dmin", old_pause, new_pause)

        hass.config_entries.async_update_entry(
            entry,
            options=options,
            minor_version=2
        )
        _LOGGER.info("Updated minor version to 2")

    # Migrate 2.2 → 2.3: the smart-plug "Solar Only" mode was split. Its old
    # behavior (run while battery SOC > minimum) is now "Solar Priority", and
    # the key "Solar Only" was reused for a new target-gated mode. Flag plug
    # load entries so the operating-mode select migrates its restored
    # "Solar Only" state to "Solar Priority" exactly once (see select.py).
    if entry.version == 2 and getattr(entry, 'minor_version', 0) < 3:
        new_data = dict(entry.data)
        # An entry this old still stores the pre-rename entry_type, so match
        # the legacy value as well as the current one.
        if (
            entry.data.get(ENTRY_TYPE)
            in (ENTRY_TYPE_LOAD, _LEGACY_ENTRY_TYPE_CHARGER)
            and entry.data.get(CONF_DEVICE_TYPE) == DEVICE_TYPE_PLUG
        ):
            new_data[MIGRATE_PLUG_SOLAR_ONLY_FLAG] = True
        hass.config_entries.async_update_entry(
            entry, data=new_data, minor_version=3
        )
        _LOGGER.info("Updated minor version to 3")

    # Migrate 2.3 → 2.4: the Excess export threshold and the grid export limit
    # collapsed into ONE field. `grid_export_limit` is now the physical export
    # ceiling; the Excess trigger derives from it as limit − trigger margin
    # (default 500 W). Seed the limit as old threshold + margin so the
    # effective trigger point does not move. Only grid-tied hubs (≥1 grid CT)
    # are seeded - off-grid Excess is battery-side only, and a seeded limit
    # would wrongly enable the clipping forecast maths there.
    if entry.version == 2 and getattr(entry, 'minor_version', 0) < 4:
        options = dict(entry.options)
        is_hub = entry.data.get(ENTRY_TYPE, ENTRY_TYPE_HUB) == ENTRY_TYPE_HUB
        has_grid_cts = any(
            get_entry_value(entry, conf, None)
            for conf in (
                CONF_PHASE_A_CURRENT_ENTITY_ID,
                CONF_PHASE_B_CURRENT_ENTITY_ID,
                CONF_PHASE_C_CURRENT_ENTITY_ID,
            )
        )
        if is_hub and has_grid_cts and not options.get(CONF_GRID_EXPORT_LIMIT):
            old_threshold = get_entry_value(
                entry, CONF_EXCESS_EXPORT_THRESHOLD, DEFAULT_EXCESS_EXPORT_THRESHOLD
            )
            options[CONF_GRID_EXPORT_LIMIT] = (
                old_threshold + DEFAULT_EXCESS_TRIGGER_MARGIN
            )
            options.setdefault(
                CONF_EXCESS_TRIGGER_MARGIN, DEFAULT_EXCESS_TRIGGER_MARGIN
            )
            _LOGGER.info(
                "Migrated excess_export_threshold %sW to grid_export_limit %sW"
                " (trigger stays at limit - %sW margin)",
                old_threshold,
                options[CONF_GRID_EXPORT_LIMIT],
                DEFAULT_EXCESS_TRIGGER_MARGIN,
            )
        hass.config_entries.async_update_entry(
            entry, options=options, minor_version=4
        )
        _LOGGER.info("Updated minor version to 4")

    # Migrate 2.4 → 2.5: "charger" was the codebase's generic word for a
    # managed device, but a smart plug, a hot water tank and a power station
    # are not chargers. The stored strings follow the code rename: the
    # entry_type VALUE "charger" becomes "load", and the priority KEY
    # "charger_priority" becomes "load_priority" in both data and options.
    #
    # Idempotent by construction - each rewrite is conditional on the legacy
    # spelling still being present - and load-scoped: a hub, inverter or group
    # entry carries neither, so it passes through with only its minor_version
    # bumped. CONF_CHARGER_ID is deliberately NOT touched: it holds the OCPP
    # charge-point identifier, which really is a charger's.
    if entry.version == 2 and getattr(entry, 'minor_version', 0) < 5:
        data = dict(entry.data)
        options = dict(entry.options)
        changed = []

        if data.get(ENTRY_TYPE) == _LEGACY_ENTRY_TYPE_CHARGER:
            data[ENTRY_TYPE] = ENTRY_TYPE_LOAD
            changed.append(f"{ENTRY_TYPE}={ENTRY_TYPE_LOAD}")

        for store, label in ((data, "data"), (options, "options")):
            if _LEGACY_CONF_CHARGER_PRIORITY not in store:
                continue
            value = store.pop(_LEGACY_CONF_CHARGER_PRIORITY)
            # A half-migrated entry (both spellings present) keeps the new
            # key's value - it is the one every reader already uses.
            store.setdefault(CONF_LOAD_PRIORITY, value)
            changed.append(f"{label}.{CONF_LOAD_PRIORITY}")

        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=5
        )
        if changed:
            _LOGGER.info(
                "Migrated %s to the load naming: %s", entry.title, ", ".join(changed)
            )
        _LOGGER.info("Updated minor version to 5")

    # Migrate 2.5 → 2.6: the charge-register write deadband stopped being a
    # percentage of the normal value and became an absolute figure in watts
    # (CONF_CHARGE_CONTROL_DEADBAND_W). The two cannot be converted here - the
    # normal value is an entity read, not a stored number - and reading the old
    # number as watts would be far worse than dropping it: a stored 5 would mean
    # 5 W, which is no deadband at all on registers that go over Modbus and in
    # some firmwares to EEPROM. So the legacy key is dropped and the new default
    # applies; an inverter whose deadband was deliberately tuned needs it set
    # again, which the release notes say.
    #
    # Inverter-scoped and idempotent: only an entry still carrying the legacy
    # spelling is touched, and every other entry type passes through with just
    # its minor_version bumped.
    if entry.version == 2 and getattr(entry, "minor_version", 0) < 6:
        data = dict(entry.data)
        options = dict(entry.options)
        dropped = [
            label
            for store, label in ((data, "data"), (options, "options"))
            if store.pop(_LEGACY_CONF_CHARGE_CONTROL_DEADBAND, None) is not None
        ]
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=6
        )
        if dropped:
            _LOGGER.info(
                "%s: the percentage write deadband was dropped from %s - the"
                " setting is now absolute watts, defaulting to %sW",
                entry.title,
                ", ".join(dropped),
                DEFAULT_CHARGE_CONTROL_DEADBAND_W,
            )
        _LOGGER.info("Updated minor version to 6")

    # 2.7: inverter entries declare their FEATURES (PV array / battery /
    # battery write-control) on the first page of their setup, and the pages
    # for undeclared sections are not shown. Entries from before the list
    # existed get it inferred from what they had configured, and the keys of
    # every undeclared section are cleared - the form had been saving *Battery
    # max charge power* at its default on PV-only entries, and that phantom
    # pack took a share of every fleet sum (2026-09-03, live).
    if entry.version == 2 and getattr(entry, "minor_version", 0) < 7:
        options = dict(entry.options)
        if (
            entry.data.get(ENTRY_TYPE) == ENTRY_TYPE_INVERTER
            and CONF_INVERTER_FEATURES not in options
        ):
            features = infer_inverter_features({**entry.data, **options})
            options[CONF_INVERTER_FEATURES] = features
            strip_unfeatured_inverter_options(options, features)
            _LOGGER.info(
                "%s: inverter features inferred as %s", entry.title, features or "none"
            )
        hass.config_entries.async_update_entry(entry, options=options, minor_version=7)
        _LOGGER.info("Updated minor version to 7")

    # 2.8: drop the pre-2.4 export threshold. The <4 step above derived
    # ``grid_export_limit`` from it (limit = threshold + trigger margin) and
    # nothing has read it since; it only survived because that step copied the
    # options forward wholesale. Pruned AFTER the derivation, so a 2.1 entry
    # still reaches 2.8 correctly in the one migration pass.
    if entry.version == 2 and getattr(entry, "minor_version", 0) < 8:
        data = dict(entry.data)
        options = dict(entry.options)
        dropped = [
            label
            for store, label in ((data, "data"), (options, "options"))
            if store.pop(CONF_EXCESS_EXPORT_THRESHOLD, None) is not None
        ]
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=8
        )
        if dropped:
            _LOGGER.info(
                "%s: dropped the legacy export threshold from %s - the export"
                " limit has been its own setting since 2.4",
                entry.title,
                ", ".join(dropped),
            )
        _LOGGER.info("Updated minor version to 8")

    # 2.9: the wiring-topology setting is gone. What it answered is now the
    # inverter's own input (grid side): Series -> "the grid flows through this
    # inverter" (one per hub, the lowest entry_id - see
    # helpers.legacy_topology_to_input), Parallel -> no input. Inverter-scoped
    # and idempotent: an entry without the legacy key is only version-bumped.
    # A hub entry keeps its legacy key untouched - the inverter import reads it
    # off the hub (strip_hub_inverter_fields) and converts it there.
    if entry.version == 2 and getattr(entry, "minor_version", 0) < 9:
        data = dict(entry.data)
        options = dict(entry.options)
        if data.get(ENTRY_TYPE) == ENTRY_TYPE_INVERTER:
            if LEGACY_WIRING_TOPOLOGY in data:
                options.setdefault(LEGACY_WIRING_TOPOLOGY, data[LEGACY_WIRING_TOPOLOGY])
            legacy_topology_to_input(
                hass, data.get(CONF_HUB_ENTRY_ID), entry.entry_id, options
            )
            data.pop(LEGACY_WIRING_TOPOLOGY, None)
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=9
        )
        _LOGGER.info("Updated minor version to 9")

    # 2.10: a charger's phase count is the number of legs that are SET - an
    # unused leg is None. A leg that repeated an earlier leg's phase (the old
    # way to mark it unused) becomes None; the phase mask is unchanged.
    if entry.version == 2 and getattr(entry, "minor_version", 0) < 10:
        data = dict(entry.data)
        options = dict(entry.options)
        if data.get(ENTRY_TYPE) == ENTRY_TYPE_LOAD and unuse_repeated_legs(
            data, options
        ):
            _LOGGER.info("%s: repeated charger legs stored as unused", entry.title)
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=10
        )
        _LOGGER.info("Updated minor version to 10")

    # 2.11: an export limit of 0 now means ZERO export and an empty one no
    # limit (owner, 2026-12-10). A stored 0 was written meaning "no limit", so
    # it becomes empty; the per-phase limit likewise. Idempotent: a second run
    # finds no 0 left.
    if entry.version == 2 and getattr(entry, "minor_version", 0) < 11:
        data = dict(entry.data)
        options = dict(entry.options)
        if data.get(ENTRY_TYPE, ENTRY_TYPE_HUB) == ENTRY_TYPE_HUB:
            for store in (data, options):
                for key in (CONF_GRID_EXPORT_LIMIT, CONF_GRID_EXPORT_LIMIT_PER_PHASE):
                    if key in store and store[key] is not None and float(store[key]) == 0:
                        store[key] = None
                        _LOGGER.info("%s: stored %s 0 (meant no limit) cleared", entry.title, key)
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=11
        )
        _LOGGER.info("Updated minor version to 11")

    # 2.12: the PV clipping forecast is gone (owner, 2026-12-11) - the battery
    # ceiling is Load Insights' Max SOC through the Normal SOC ceiling source. Its
    # settings are dropped from every entry. Idempotent: a rerun finds none.
    if entry.version == 2 and getattr(entry, "minor_version", 0) < 12:
        data = dict(entry.data)
        options = dict(entry.options)
        for store in (data, options):
            for key in (*LEGACY_FORECAST_HUB_KEYS, *LEGACY_FORECAST_INVERTER_KEYS):
                store.pop(key, None)
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, minor_version=12
        )
        _LOGGER.info("Updated minor version to 12")

    return True


def to_v3(data: dict, options: dict) -> tuple[dict, dict]:
    """The 2.12 shape to 3.0's, on copies: a hub states its site type - off-grid with no grid current sensor or
    with a generator on the grid input (Kozolec), grid-tied otherwise; nothing else moves. The grid meter
    device and the grid total sensor stay unset (the import fills the grid meter)."""
    data, options = dict(data), dict(options)
    if data.get(ENTRY_TYPE, ENTRY_TYPE_HUB) == ENTRY_TYPE_HUB and "site_type" not in options:
        merged = {**data, **options}
        cts = any(merged.get(k) for k in _CT_KEYS)
        options["site_type"] = "grid_tied" if cts and not merged.get("grid_input_is_generator") else "off_grid"
        # 2.x read an unset breaker as the default; a 3.0 hub with a site type has none - keep what it ran with
        if merged.get(CONF_MAIN_BREAKER_RATING) is None:
            options[CONF_MAIN_BREAKER_RATING] = DEFAULT_MAIN_BREAKER_RATING
    return data, options


# 3.2 -> 3.3: keys 2.x wrote on a hub for entities of its own that 3.x no longer has (nothing reads them any more)
_DEAD_HUB_KEYS = ("allow_grid_charging_entity_id", "battery_soc_target_entity_id", "charging_mode_entity_id",
                  "power_buffer_entity_id")


def drop_dead_hub_keys(data: dict, options: dict) -> tuple[dict, dict]:
    """On copies: the 2.x hub's own-entity keys, gone from both stores."""
    return ({k: v for k, v in data.items() if k not in _DEAD_HUB_KEYS},
            {k: v for k, v in options.items() if k not in _DEAD_HUB_KEYS})


def prune_deleted_inputs(options: dict, key: str, is_gone) -> dict:
    """On a copy: the entity ids under ``key`` that ``is_gone`` says were deleted for good."""
    kept = [e for e in options.get(key) or [] if not is_gone(e)]
    return {**options, key: kept} if key in options and len(kept) != len(options[key]) else dict(options)
