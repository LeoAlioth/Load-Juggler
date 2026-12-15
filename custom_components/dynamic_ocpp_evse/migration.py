"""The import of the Load Insights entry (3.0.0, spec 6.1-6.2 steps 1-3). Load Juggler's own entries keep their
domain (dynamic_ocpp_evse - the Marketplace refuses an update that changes it, Gitea #56) and migrate in place
through async_migrate_entry; the load_insights entry becomes a Load detection and a Forecasts part under a hub, its
inverters merged onto the hub's inverter entries, through the import flow. Steps 4-8 (the registry rows, the stores,
the Energy dashboard link, the old entry's removal) run in the new entry's setup while its data still carries
``migrated_from`` (Task 13).

Run once in the background after Home Assistant has started; running it again creates nothing new (an old entry a
new entry's migrated_from names is skipped)."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntryDisabler
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ENTITY_ID, CONF_GRID_METER_DEVICE, CONF_HUB_ENTRY_ID, CONF_INSIGHTS_READINGS,
    CONF_INVERTER_READINGS_ONLY, CONF_NAME, CONF_PHASE_A_CURRENT_ENTITY_ID, CONF_PHASE_B_CURRENT_ENTITY_ID,
    CONF_PHASE_C_CURRENT_ENTITY_ID, CONF_PHASE_VOLTAGE, DOMAIN, ENTRY_TYPE, ENTRY_TYPE_DETECTION,
    ENTRY_TYPE_FORECASTS, ENTRY_TYPE_HUB, ENTRY_TYPE_INVERTER, LEGACY_INSIGHTS_DOMAIN,
)
from .helpers import move_device_entry
from .legacy import insights as legacy_insights
from .migration_inverters import (
    agree, apply_insights_description, description_of, house_rows, pair, same_point,
)

_LOGGER = logging.getLogger(__name__)

MIGRATED_FROM = "migrated_from"
_CTS = (CONF_PHASE_A_CURRENT_ENTITY_ID, CONF_PHASE_B_CURRENT_ENTITY_ID, CONF_PHASE_C_CURRENT_ENTITY_ID)
STATS_DAYS = 3


def legacy_entries(hass) -> list:
    """The Load Insights entries to import (it has no discovery, so none is ever ignored)."""
    return hass.config_entries.async_entries(LEGACY_INSIGHTS_DOMAIN)


def _done(hass) -> dict:
    return {e.data[MIGRATED_FROM]["entry_id"]: e.entry_id for e in hass.config_entries.async_entries(DOMAIN)
            if isinstance(e.data.get(MIGRATED_FROM), dict)}


async def _create(hass, title, data, options, unique_id=None, disabled=False):
    if disabled:
        # added disabled, so Home Assistant never sets it up - not set up, then disabled a moment later (#57 M2)
        import inspect
        from types import MappingProxyType

        from homeassistant.config_entries import ConfigEntry

        from .config_flow.flow import LoadJugglerConfigFlow

        kw = {"data": data, "options": options, "domain": DOMAIN, "title": title, "unique_id": unique_id,
              "source": SOURCE_IMPORT, "version": LoadJugglerConfigFlow.VERSION,
              "minor_version": LoadJugglerConfigFlow.MINOR_VERSION, "disabled_by": ConfigEntryDisabler.USER,
              "discovery_keys": MappingProxyType({}), "subentries_data": None}
        accepted = inspect.signature(ConfigEntry.__init__).parameters
        entry = ConfigEntry(**{k: v for k, v in kw.items() if k in accepted})
        await hass.config_entries.async_add(entry)
        return entry
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_IMPORT},
        data={"legacy": {"title": title, "data": data, "options": options, "unique_id": unique_id}})
    entry = result.get("result")
    if entry is None:
        raise RuntimeError(f"import of {title} did not create an entry: {result.get('reason')}")
    return entry


_WAS_DISABLED = "import_was_disabled"


async def _retire(hass, old) -> bool:
    """Step 1: the old entry disabled (its code, if still installed, unloads it and never loads it again);
    returns whether the user had disabled it already - stamped on the old entry first, so a retry does not read
    the import's own disabling as the user's (review I1)."""
    if _WAS_DISABLED not in old.data:
        hass.config_entries.async_update_entry(old, data={**old.data, _WAS_DISABLED: old.disabled_by is not None})
    if old.disabled_by is None:
        await hass.config_entries.async_set_disabled_by(old.entry_id, ConfigEntryDisabler.USER)
    return bool(old.data[_WAS_DISABLED])


def _part(hass, hub_id, kind):
    """An Insights part already under the hub (at most one of each per site): a retry reuses it."""
    return next((e for e in hass.config_entries.async_entries(DOMAIN)
                 if e.data.get(ENTRY_TYPE) == kind and e.data.get(CONF_HUB_ENTRY_ID) == hub_id), None)


def _marker(old, was_disabled) -> dict:
    return {MIGRATED_FROM: {"domain": old.domain, "entry_id": old.entry_id, "was_disabled": was_disabled}}


async def _dashboard(hass):
    from .config_flow.helpers import _energy_site, _grid_meter_suggestion

    site = await _energy_site(hass)
    return site, _grid_meter_suggestion(hass, site)


def insights_hub(hass, hubs: list, meter_device) -> str | None:
    """The hub Load Insights joins: the one whose grid readings are the dashboard's grid meter, else the only
    hub; None (a new hub) when several hubs leave it open (review I2). Disabled hubs are never chosen."""
    hubs = [h for h in hubs if h.disabled_by is None]
    if not hubs:
        return None
    registry = er.async_get(hass)
    for hub in hubs:
        merged = {**hub.data, **hub.options}
        devices = {getattr(registry.async_get(merged.get(k) or ""), "device_id", None) for k in _CTS}
        if meter_device and (merged.get(CONF_GRID_METER_DEVICE) == meter_device or meter_device in devices):
            return hub.entry_id
    return hubs[0].entry_id if len(hubs) == 1 else None


async def _house_stats(hass, entity_ids: set) -> dict:
    """{entity id: {row start: mean}} over the last STATS_DAYS days, 5-minute rows."""
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import statistics_during_period

    start = dt_util.utcnow() - timedelta(days=STATS_DAYS)
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, start, None, set(entity_ids), "5minute", None, {"mean"})
    return {eid: {r["start"]: r["mean"] for r in rs if r.get("mean") is not None} for eid, rs in rows.items()}


async def _stat_units(hass, entity_ids: set) -> dict:
    """{statistic id: unit} from the recorder's statistics metadata; {} when it can't be read."""
    try:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import get_metadata

        meta = await get_instance(hass).async_add_executor_job(
            lambda: get_metadata(hass, statistic_ids={e for e in entity_ids if e.startswith("sensor.")}))
        return {sid: m[1].get("unit_of_measurement") for sid, m in meta.items()}
    except Exception:  # noqa: BLE001 - no recorder (tests) or no metadata: the states decide alone
        return {}


async def async_merge_inverter(hass, options: dict, insights_inv: dict, voltage: float, grid: list) -> tuple[dict, bool]:
    """One inverter entry's options with Load Insights' description merged in, and whether the two still differ
    (then both are kept and the repair asks). ``grid`` is the hub's grid readings, (entity id, is amps)."""
    if same_point(options, insights_inv):
        return options, False
    stat_units = await _stat_units(hass, {v for v in options.values() if isinstance(v, str)} | {eid for eid, _ in grid})

    def unit_of(eid):
        # the state's unit, else the statistics' own (a source not loaded yet at the import)
        state = hass.states.get(eid)
        return (state.attributes.get("unit_of_measurement") if state else None) or stat_units.get(eid)

    # a grid "current" field may hold a power sensor (Dom: the Deye's external CT power, W); unknown stays amps
    grid = [(eid, unit_of(eid) is None or unit_of(eid).upper() in ("A", "MA")) for eid, _ in grid]
    mine = description_of(options, unit_of)
    try:
        ids = {v for d in (mine, insights_inv) for k, v in d.items() if k.startswith(("power", "current")) and v}
        stats = await _house_stats(hass, ids | {eid for eid, _ in grid})
        grid_rows: dict = {}
        if grid and all(eid in stats for eid, _ in grid):
            common = set.intersection(*(set(stats[eid]) for eid, _ in grid))
            grid_rows = {t: sum(stats[eid][t] * (voltage if amps else 1.0) for eid, amps in grid) for t in common}
        agreed = agree(house_rows(mine, stats, grid_rows, voltage), house_rows(insights_inv, stats, grid_rows, voltage))
    except Exception as err:  # noqa: BLE001 - no statistics is "can't tell", never a failed import
        _LOGGER.debug("Inverter statistics not readable: %s", err)
        agreed = False
    if not agreed:
        return {**options, CONF_INSIGHTS_READINGS: dict(insights_inv)}, True
    registry = er.async_get(hass)
    own_out = [v for k, v in insights_inv.items() if k.startswith(("power_", "current_")) and v]
    # per-phase outputs only: a total-only description would empty all three output fields (review I4)
    on_own_device = bool(own_out) and all(
        getattr(registry.async_get(e), "device_id", None) == insights_inv.get("device") for e in own_out)
    theirs_n = len([k for k in insights_inv if k not in ("topology", "device")])
    mine_n = len([k for k in mine if k != "topology"])
    mine_out = [v for k, v in mine.items() if k.startswith(("power_", "current_")) and v]
    mine_on_own = bool(mine_out) and all(
        getattr(registry.async_get(e), "device_id", None) == insights_inv.get("device") for e in mine_out)
    # the fuller description; on a tie the one on the inverter's own device (Kozolec: MultiPlus output over the GX)
    take = on_own_device and (theirs_n > mine_n or (theirs_n == mine_n and not mine_on_own))
    if take:
        return apply_insights_description(options, insights_inv), False
    # agreed but Load Juggler's kept: Load Insights goes on reading its own (detection can't use a description it
    # wasn't set up with - Andrej's SolarEdge by phase currents left the solar out), with no repair to ask
    return {**options, CONF_INSIGHTS_READINGS: dict(insights_inv)}, False


async def _import_insights(hass, old, idmap) -> None:
    was_disabled = await _retire(hass, old)
    options = legacy_insights.upgrade(dict(old.options))
    parts = legacy_insights.split(options)
    if parts.dropped:
        _LOGGER.info("Load Insights options no part keeps: %s", sorted(parts.dropped))
    site, suggestion = await _dashboard(hass)
    hubs = [h for h in hass.config_entries.async_entries(DOMAIN) if h.data.get(ENTRY_TYPE) == ENTRY_TYPE_HUB]
    meter = suggestion.get(CONF_GRID_METER_DEVICE)
    hub_id = insights_hub(hass, hubs, meter)
    if hub_id is None:
        # an Insights-only site: a hub from the dashboard - breaker empty, no loads, so no control
        name = old.title or old.data.get(CONF_NAME) or "Home"
        # marked as the Load Insights entry's hub, so a retry after a failure further on finds it (idmap) again
        marker = {MIGRATED_FROM: {"domain": old.domain, "entry_id": f"{old.entry_id}_hub", "was_disabled": False}}
        hub = await _create(hass, name, {CONF_NAME: name, CONF_ENTITY_ID: "dynamic_ocpp_evse", ENTRY_TYPE: ENTRY_TYPE_HUB,
                                         **marker}, {k: v for k, v in suggestion.items() if v not in (None, "", [])})
        hub_id = idmap[f"{old.entry_id}_hub"] = hub.entry_id
    else:
        hub = hass.config_entries.async_get_entry(hub_id)
        if meter and not hub.options.get(CONF_GRID_METER_DEVICE):
            hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_GRID_METER_DEVICE: meter})
    # its inverters onto the hub's inverter entries (spec 4.3)
    from .registry import get_inverters_for_hub

    entries = get_inverters_for_hub(hass, hub_id, include_readings_only=True)
    registry = er.async_get(hass)
    merged_hub = {**hub.data, **hub.options}
    voltage = float(merged_hub.get(CONF_PHASE_VOLTAGE) or 230)
    grid = [(merged_hub[k], True) for k in _CTS if merged_hub.get(k)]

    def device_of(entry):
        for k in ("inverter_output_phase_a_entity_id", "inverter_output_phase_b_entity_id",
                  "inverter_output_phase_c_entity_id"):
            ent = registry.async_get(entry.options.get(k) or entry.data.get(k) or "")
            if ent is not None and ent.device_id:
                return ent.device_id
        return None

    for inv, entry in pair(parts.inverters, entries, device_of):
        if entry is None:
            readings = apply_insights_description({CONF_INVERTER_READINGS_ONLY: True, CONF_INSIGHTS_READINGS: inv}, inv)
            readings[CONF_INSIGHTS_READINGS] = dict(inv)
            await _create(hass, f"Inverter ({inv.get('device') or 'Load Insights'})",
                          {ENTRY_TYPE: ENTRY_TYPE_INVERTER, CONF_HUB_ENTRY_ID: hub_id}, readings)
            continue
        if was_disabled:
            # Load Insights was switched off: control keeps what it reads, Insights' readings wait beside it (#57 M6)
            options, differ = {**entry.options, CONF_INSIGHTS_READINGS: dict(inv)}, False
        else:
            options, differ = await async_merge_inverter(hass, dict(entry.options), inv, voltage, grid)
        hass.config_entries.async_update_entry(entry, options=options)
        if differ:
            ir.async_create_issue(hass, DOMAIN, f"inverter_readings_differ_{entry.entry_id}", is_fixable=False,
                                  severity=ir.IssueSeverity.WARNING, translation_key="inverter_readings_differ",
                                  data={"entry_id": entry.entry_id})
    # the two parts (spec 4.1); the forecasts part stands for the old entry in the id map
    name = old.title or old.data.get(CONF_NAME)  # the title is what the user renamed (Kozolec rehearsal)
    base = {CONF_HUB_ENTRY_ID: hub_id, CONF_NAME: name, **_marker(old, was_disabled)}
    if _part(hass, hub_id, ENTRY_TYPE_DETECTION) is None:
        await _create(hass, f"{name} load detection", {**base, ENTRY_TYPE: ENTRY_TYPE_DETECTION}, parts.detection,
                      disabled=was_disabled)
    forecasts = _part(hass, hub_id, ENTRY_TYPE_FORECASTS) or await _create(
        hass, f"{name} forecasts", {**base, ENTRY_TYPE: ENTRY_TYPE_FORECASTS}, parts.forecasts, disabled=was_disabled)
    idmap[old.entry_id] = forecasts.entry_id


async def async_import_all(hass) -> dict:
    """Old entry id -> new entry id. One old entry failing leaves it in place and moves on (a repair says so;
    the next start retries it). One import at a time: the first entry it creates sets the integration up, whose
    async_setup would start another."""
    import asyncio

    async with hass.data.setdefault(f"{DOMAIN}_import_lock", asyncio.Lock()):
        return await _import_all(hass)


async def _import_all(hass) -> dict:
    idmap = _done(hass)
    entries = legacy_entries(hass)
    for old in entries:
        if old.entry_id in idmap:
            continue
        try:
            await _import_insights(hass, old, idmap)
            ir.async_delete_issue(hass, DOMAIN, f"import_failed_{old.entry_id}")
        except Exception as err:  # noqa: BLE001
            _LOGGER.exception("Importing %s (%s) failed", old.title, old.domain)
            ir.async_create_issue(hass, DOMAIN, f"import_failed_{old.entry_id}", is_fixable=False,
                                  severity=ir.IssueSeverity.ERROR, translation_key="import_failed",
                                  translation_placeholders={"title": old.title, "error": str(err)})
    try:
        await async_finish_import(hass, idmap)
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Finishing the import failed")
    return idmap


# --- steps 4-8, in the new entry's setup before its platforms (spec 6.2) -------------------------------------

JUGGLER_STORES = ("ocpp_refused", "soc_written")
PART_STORES = {"detection": ("autoname", "detection.history"),
               "forecasts": ("scoring", "roomrows", "heatnudge", "solarfrozen")}
RENAMES = {"soc_target": "max_soc", "soc_minimum": "min_soc"}
GONE_STORES = {"detection": ("detection.steps",)}


def _suffix(key: str, old_id: str) -> str:
    return key[len(old_id) + 1:] if key.startswith(f"{old_id}_") else ("" if key == old_id else key)


def _move_entities(hass, old, entry, part, was_disabled) -> None:
    from .insights.parts import part_of

    ents = er.async_get(hass)
    rows = er.async_entries_for_config_entry(ents, old.entry_id)
    suffixes = {_suffix(e.unique_id, old.entry_id) for e in rows}
    for e in rows:
        uid, entity_id = e.unique_id, e.entity_id
        if part is not None:
            suffix = _suffix(uid, old.entry_id)
            if part_of(suffix) != part:
                continue
            # Load Insights' 2026-12-11 renames, for a stable 0.5.2 entry that never had them; an entity id the
            # user chose is kept
            renamed = RENAMES.get(suffix)
            if renamed and renamed not in suffixes:
                if entity_id.endswith(f"_{suffix}"):
                    new_id = entity_id[: -len(suffix)] + renamed
                    if ents.async_get(new_id) is None:
                        ents.async_update_entity(entity_id, new_entity_id=new_id)
                        entity_id = new_id
                suffix = renamed
            uid = f"{entry.entry_id}_{suffix}"
        ents.async_update_entity_platform(entity_id, DOMAIN, new_config_entry_id=entry.entry_id,
                                          **({"new_unique_id": uid} if uid != e.unique_id else {}))
        if e.disabled_by == er.RegistryEntryDisabler.CONFIG_ENTRY and not was_disabled:
            ents.async_update_entity(entity_id, disabled_by=None)


def _device_part(hass, device, old, keys, part_of) -> str:
    """The Insights part a Load Insights device goes to: Forecasts if it holds any forecast entity (the site device,
    and a dashboard device's forecast device - keyed "load_<label>" like a named load's in 0.5.x, stage 0
    2026-12-14), else Detection if it holds a detection entity; by its key only when it holds none. A part may
    remove a device it does not know, and that takes the entities on it along."""
    parts = set()
    for e in er.async_entries_for_device(er.async_get(hass), device.id, include_disabled_entities=True):
        if e.config_entry_id == old.entry_id:
            parts.add(part_of(_suffix(e.unique_id, old.entry_id)))
        else:
            other = hass.config_entries.async_get_entry(e.config_entry_id or "")
            if other is not None and other.data.get(ENTRY_TYPE) in (ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS):
                parts.add(other.data[ENTRY_TYPE])
    if parts:
        return ENTRY_TYPE_FORECASTS if ENTRY_TYPE_FORECASTS in parts else ENTRY_TYPE_DETECTION
    suffix = _suffix(keys[0], old.entry_id) if keys else ""
    return part_of(suffix) if suffix else ENTRY_TYPE_FORECASTS


def _move_devices(hass, old, entry, part, was_disabled) -> None:
    from homeassistant.helpers import device_registry as dr

    from .insights.parts import part_of

    devs, ents = dr.async_get(hass), er.async_get(hass)
    for d in dr.async_entries_for_config_entry(devs, old.entry_id):
        # a device has one owner: moving it drops the entities the old entry still owns on it, so it waits until
        # none is left and then goes to the part it belongs to - whichever part finishes last (review I5)
        if any(e.config_entry_id == old.entry_id
               for e in er.async_entries_for_device(ents, d.id, include_disabled_entities=True)):
            continue
        keys = [k for dom, k in d.identifiers if dom == old.domain]
        target = entry
        if part is not None:
            kind = _device_part(hass, d, old, keys, part_of)
            target = entry if kind == part else (_part(hass, entry.data.get(CONF_HUB_ENTRY_ID), kind) or entry)
        ids = {(DOMAIN, k.replace(old.entry_id, target.entry_id, 1)) if dom == old.domain else (dom, k)
               for dom, k in d.identifiers}
        move_device_entry(devs, d.id, old.entry_id, target.entry_id, new_identifiers=ids)
        if d.disabled_by == dr.DeviceEntryDisabler.CONFIG_ENTRY and not was_disabled:
            devs.async_update_device(d.id, disabled_by=None)


async def _move_stores(hass, old, entry, part) -> None:
    import os

    from homeassistant.helpers.storage import STORAGE_DIR, Store

    names = PART_STORES[part] if part else JUGGLER_STORES
    for name in names:
        src = Store(hass, 1, f"{old.domain}.{old.entry_id}.{name}")
        data = await src.async_load()
        if data is not None:
            await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.{name}").async_save(data)
        await src.async_remove()
    for name in GONE_STORES.get(part, ()):
        await Store(hass, 1, f"{old.domain}.{old.entry_id}.{name}").async_remove()
    if part == "detection":
        # the raw detection file (DetectionRunner writes it itself, not through a Store): renamed on disk
        src = hass.config.path(STORAGE_DIR, f"{old.domain}.{old.entry_id}.detection")
        dst = hass.config.path(STORAGE_DIR, f"{DOMAIN}.{entry.entry_id}.detection")

        def _rename():
            if os.path.exists(src):
                os.replace(src, dst)

        await hass.async_add_executor_job(_rename)


async def _async_point_energy(hass, old_id: str, new_id: str) -> None:
    """The Energy dashboard's solar sources that named the old entry's forecast name the forecasts part's."""
    from homeassistant.components.energy.data import async_get_manager

    manager = await async_get_manager(hass)
    sources, changed = [], False
    for s in (manager.data or {}).get("energy_sources") or []:
        ids = s.get("config_entry_solar_forecast")
        if ids and old_id in ids:
            s, changed = {**s, "config_entry_solar_forecast": [new_id if i == old_id else i for i in ids]}, True
        sources.append(s)
    if changed:
        await manager.async_update({"energy_sources": sources})


def _drop_issues(hass, old) -> None:
    reg = ir.async_get(hass)
    for domain, issue_id in list(reg.issues):
        if domain == old.domain and old.entry_id in issue_id:
            ir.async_delete_issue(hass, domain, issue_id)


def _still_named(hass, old_id: str, entry_id: str) -> bool:
    """Something still belongs to the old entry: an entity, a device, or a new entry not yet finished."""
    from homeassistant.helpers import device_registry as dr

    return bool(er.async_entries_for_config_entry(er.async_get(hass), old_id)
                or dr.async_entries_for_config_entry(dr.async_get(hass), old_id)
                or any((e.data.get(MIGRATED_FROM) or {}).get("entry_id") == old_id and e.entry_id != entry_id
                       for e in hass.config_entries.async_entries(DOMAIN)))


async def async_complete_import(hass, entry) -> None:
    """Steps 4-8 for an imported entry; each skips what is done, so a stop halfway finishes at the next start.
    A failure raises the migration_failed repair and ConfigEntryNotReady (the entry retries)."""
    from homeassistant.exceptions import ConfigEntryNotReady

    marker = entry.data.get(MIGRATED_FROM)
    if not isinstance(marker, dict):
        return
    old = hass.config_entries.async_get_entry(marker.get("entry_id", ""))
    kind = entry.data.get(ENTRY_TYPE)
    part = kind if kind in (ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS) else None
    was_disabled = bool(marker.get("was_disabled"))
    step = "entities"
    try:
        if old is not None:
            _move_entities(hass, old, entry, part, was_disabled)
            step = "devices"
            _move_devices(hass, old, entry, part, was_disabled)
            step = "stores"
            await _move_stores(hass, old, entry, part)
            if part == ENTRY_TYPE_FORECASTS:
                step = "energy dashboard"
                await _async_point_energy(hass, old.entry_id, entry.entry_id)
            step = "repairs"
            _drop_issues(hass, old)
        step = "removing the old entry"
        hass.config_entries.async_update_entry(entry, data={k: v for k, v in entry.data.items() if k != MIGRATED_FROM})
        if old is not None and not _still_named(hass, old.entry_id, entry.entry_id):
            await hass.config_entries.async_remove(old.entry_id)
    except Exception as err:
        ir.async_create_issue(hass, DOMAIN, f"migration_failed_{entry.entry_id}", is_fixable=False,
                              severity=ir.IssueSeverity.ERROR, translation_key="migration_failed",
                              translation_placeholders={"title": old.title if old else entry.title, "step": step,
                                                        "error": str(err)})
        raise ConfigEntryNotReady(f"finishing the import of {entry.title} failed at {step}: {err}") from err
    ir.async_delete_issue(hass, DOMAIN, f"migration_failed_{entry.entry_id}")


# --- after every entry is in (spec 6.3) ------------------------------------------------------------------------

OLD_DOMAINS = (LEGACY_INSIGHTS_DOMAIN,)


def _clear_linked_fields(hass, entry, data: dict, options: dict, parts: set) -> None:
    """Spec 4.5: a field naming an Insights part's own sensor is cleared when the direct read finds that same
    sensor - the link then follows it by unique id. A field naming anything else is the user's choice and stays."""
    from types import SimpleNamespace

    from .insights.link import LOAD_FIGURES, SITE_FIGURES, linked_entity

    ents = er.async_get(hass)
    for key in (*SITE_FIGURES, *LOAD_FIGURES):
        value = options.get(key) if key in options else data.get(key)
        row = ents.async_get(value) if isinstance(value, str) and value else None
        if row is None and isinstance(value, str):
            # an entity id the import renamed (RENAMES: home_soc_target -> home_max_soc) - #57 M3
            for old_suffix, new_suffix in RENAMES.items():
                if value.endswith(f"_{old_suffix}"):
                    row = ents.async_get(value[: -len(old_suffix)] + new_suffix)
                    value = row.entity_id if row is not None else value
        if row is None or row.config_entry_id not in parts:
            continue
        probe = SimpleNamespace(entry_id=entry.entry_id, data={k: v for k, v in data.items() if k != key},
                                options={k: v for k, v in options.items() if k != key})
        if linked_entity(hass, probe, key) == value:
            options.pop(key, None)
            data.pop(key, None)


async def _drop_old_card_resources(hass) -> None:
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    data = hass.data.get(LOVELACE_DATA)
    if data is None or data.resource_mode != "storage":
        return
    await data.resources.async_get_info()
    for item in list(data.resources.async_items()):
        if item.get("url", "").startswith(tuple(f"/{d}/" for d in OLD_DOMAINS)):
            await data.resources.async_delete_item(item["id"])


async def _check_old_folders(hass) -> None:
    import os

    folders = await hass.async_add_executor_job(
        lambda: [d for d in OLD_DOMAINS if os.path.isdir(hass.config.path("custom_components", d))])
    if folders:
        ir.async_create_issue(hass, DOMAIN, "legacy_folders", is_fixable=False, severity=ir.IssueSeverity.WARNING,
                              translation_key="legacy_folders",
                              translation_placeholders={"folders": ", ".join(f"custom_components/{d}" for d in folders)})
    else:
        ir.async_delete_issue(hass, DOMAIN, "legacy_folders")


async def async_finish_import(hass, id_map: dict) -> None:
    """Direct-link fields cleared, old card resources removed, leftover folders reported; each step on its own so
    one failing leaves the rest done."""
    entries = hass.config_entries.async_entries(DOMAIN)
    parts = {e.entry_id for e in entries if e.data.get(ENTRY_TYPE) in (ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS)}
    for e in entries:
        data, options = dict(e.data), dict(e.options)
        if e.entry_id not in parts:
            _clear_linked_fields(hass, e, data, options, parts)
        if data != dict(e.data) or options != dict(e.options):
            hass.config_entries.async_update_entry(e, data=data, options=options)
    if not any(e.disabled_by is None for d in OLD_DOMAINS for e in hass.config_entries.async_entries(d)):
        # no old entry runs any more: the old names forward to the new services, not to old code (#57 M5)
        from .legacy.services import async_register_legacy_services

        async_register_legacy_services(hass, take_over=True)
    for step in (lambda: _drop_old_card_resources(hass),
                 lambda: _check_old_folders(hass)):
        try:
            await step()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("A clean-up step after the import failed")
    if not any(hass.config_entries.async_entries(d, include_ignore=True) for d in OLD_DOMAINS):
        reg = ir.async_get(hass)
        for domain, issue_id in list(reg.issues):
            if domain in OLD_DOMAINS:
                ir.async_delete_issue(hass, domain, issue_id)
