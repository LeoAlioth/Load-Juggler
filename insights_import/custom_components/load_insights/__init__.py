"""Load Insights - consumption forecasts from what the Energy dashboard knows."""
from __future__ import annotations

import logging

from homeassistant.components.energy.data import async_get_manager
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.helpers.debounce import Debouncer

from .const import (
    CONF_FORECAST_EXCLUDE,
    CONF_NAME,
    CONF_PAIR_REVISION,
    CONF_PLAN_CHARGERS_SEEDED,
    CONF_PLAN_EXCLUDE_MAX,
    DEFAULT_NAME,
    DOMAIN,
    JUGGLER_DEVICE_TYPE,
    JUGGLER_DOMAIN,
    JUGGLER_EVSE,
    OCPP_DOMAIN,
    SERVICE_BACKFILL_STATISTICS,
    SERVICE_NAME_LOAD,
    SERVICE_PROFILE_PASSES,
    SERVICE_RESET_DETECTION,
    CONF_PLAN_FULL_SOC,
    CONF_PLAN_MINIMUM_FLOOR,
    CONF_PLAN_TARGET_MARGIN,
)
from .coordinator import InsightsCoordinator
from .detection import DetectionRunner, RuntimeData, area_id, loaded, runner_of
from .insights.inputs import migrate_inputs, relink
from .insights.model import SiteModel
from .insights.renames import follow_renames
from .repairs import async_dashboard_renamed

_LOGGER = logging.getLogger(__name__)

# how long renamed entities are gathered before they are followed
RENAME_SETTLE_S = 5.0

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON, Platform.NUMBER]
# options a planning slider moves (number.py): a change to these alone re-plans, never reloads
PLAN_LIVE_KEYS = frozenset({CONF_PLAN_FULL_SOC, CONF_PLAN_MINIMUM_FLOOR, CONF_PLAN_TARGET_MARGIN})


def _loaded(hass: HomeAssistant) -> ConfigEntry | None:
    """The loaded entry these services act on - the integration rather than
    one entity, and a site has exactly one (single_config_entry)."""
    return next(iter(hass.config_entries.async_loaded_entries(DOMAIN)), None)


# The cards in frontend/: the naming / running card (2026-10-31) and the forecast card (2026-11-01, spec in
# Load Juggler's docs/plans/2026-11-01/dashboard-cards.md).
CARD_FILES = ("load-insights-card.js", "load-insights-forecast-card.js")


async def _ensure_lovelace_resource(hass: HomeAssistant, url: str) -> None:
    """Keep one Lovelace resource (a module) for ``url``, its ``?v=`` hash updated to this build's.

    A resource, not frontend.add_extra_js_url: HA's frontend (2026.10) swaps in a scoped custom-element registry
    polyfill after the extra modules have run, and forgets what they defined ("Custom element doesn't exist");
    resources load after it, like every HACS card (2026-11-02). A copy of Load Juggler's - change both."""
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    data = hass.data.get(LOVELACE_DATA)
    if data is None or data.resource_mode != "storage":
        _LOGGER.warning("Dashboard resources are kept in YAML - add %s (type module) by hand", url)
        return
    resources = data.resources
    await resources.async_get_info()  # loads the stored list before it is read
    base = url.split("?")[0]
    mine = [item for item in resources.async_items() if item.get("url", "").split("?")[0] == base]
    if not mine:
        await resources.async_create_item({"res_type": "module", "url": url})
    elif mine[0]["url"] != url or mine[0].get("type") != "module":
        await resources.async_update_item(mine[0]["id"], {"res_type": "module", "url": url})


async def _register_card(hass: HomeAssistant) -> None:
    """Serve the Load Insights cards and keep each a dashboard resource (the owner, 2026-10-31), so they need no
    resource added by hand. Each URL carries a hash of its file: a new build's card replaces a cached one."""
    import hashlib
    from pathlib import Path

    from homeassistant.components.http import StaticPathConfig

    folder = Path(__file__).parent / "frontend"
    digests = await hass.async_add_executor_job(
        lambda: {name: hashlib.sha1((folder / name).read_bytes()).hexdigest()[:10] for name in CARD_FILES}
    )
    await hass.http.async_register_static_paths(
        [StaticPathConfig(f"/load_insights/{name}", str(folder / name), False) for name in CARD_FILES]
    )
    for name, digest in digests.items():
        await _ensure_lovelace_resource(hass, f"/load_insights/{name}?v={digest}")


async def async_setup(hass: HomeAssistant, config) -> bool:
    """Register the services once, whatever entries come and go."""
    try:
        await _register_card(hass)
    except Exception:  # noqa: BLE001 - a card that will not load must not stop the integration
        _LOGGER.exception("Load Insights card not registered")

    async def _reset_detection(call) -> None:
        if (entry := _loaded(hass)) is not None:
            await entry.runtime_data.runner.async_reset(forget_names=bool(call.data.get("forget_names", False)))

    async def _name_load(call) -> None:
        """Name a load by its signature id, for one the naming page does not offer yet -
        Kozolec's fridge, whose runs the detector measures too loosely to clear
        the page's bar (2026-09-28). An empty name clears it. The name goes to every
        pair of the signature (2026-10-26) - given as the signature id (the field
        ``load_id``) or as any of its pairs' ids (the field ``signature_id``: the field names are
        the ones old automations use, but it takes a pair id, the # the sensor and the cards show; the
        two id spaces overlap, so the field says which, 2026-10-30)."""
        # a meter's own load by the meter's name - Mansarda's #11 - the grid's with none
        meter = (call.data.get("meter") or "").strip()
        by_signature = call.data.get("signature_id") is None
        if by_signature and call.data.get("load_id") is None:
            raise ServiceValidationError("Give the load's signature id (load_id) or one of its pair ids (signature_id)")
        ref = (meter, int(call.data["load_id"] if by_signature else call.data["signature_id"]))
        name = (call.data.get("name") or "").strip() or None
        entry = _loaded(hass)
        runner = runner_of(entry)
        if runner is None:
            # a rename's reload takes a minute; a call landing in it is not a wrong id (2026-10-23)
            raise ServiceValidationError("Load Insights is still loading; try again once it has")
        pair = runner.fleet.signature_head(ref) if by_signature else runner.fleet.pair(ref)
        was = pair.name if pair is not None else None
        names_before = set(runner.fleet.names())
        if not await runner.async_rename(ref, name, signature=by_signature):
            raise ServiceValidationError(
                f"No detected load has {'signature' if by_signature else 'pair'} id {ref[1]}"
                + (f" on {ref[0]}" if ref[0] else " under no meter")
                + (". A signature the detector has since joined into another no longer has its id" if by_signature
                   else ". A pair merged into another is named as what it became; one forgotten is gone"))
        if set(runner.fleet.names()) == names_before:
            return      # the same names, so the same entities and links: no reload (2026-10-23)
        # what the naming page's Done does: the entities follow the names,
        # and so do the inputs linked to the load
        rev = int(entry.options.get(CONF_PAIR_REVISION, 0)) + 1
        hass.config_entries.async_update_entry(
            entry, options=relink({**entry.options, CONF_PAIR_REVISION: rev}, was, name))

    async def _backfill_statistics(call) -> None:
        """Write the hours detection saw of a named load over its energy
        meter's statistics - for loads named before naming did it by itself,
        and after a reset (2026-09-29). Every named load when no name is
        given; running it again writes the same."""
        wanted = (call.data.get("name") or "").strip().casefold()
        entry = _loaded(hass)
        runner = runner_of(entry)
        names = [n for n in sorted(runner.fleet.names()) if not wanted or n.casefold() == wanted] if runner else []
        if wanted and not names:
            raise ServiceValidationError(f"No load is named {call.data.get('name')}")
        for name in names:
            if await runner.async_backfill_statistics(name) is None:
                _LOGGER.info("Not backfilling %s yet: its energy meter has no hour of its own; "
                             "it is filled once it has", name)

    async def _profile_passes(call) -> None:
        """Profile the next passes' detection on this machine; the report goes to the log
        and a .pstats file in the config folder (2026-11-09)."""
        runner = runner_of(_loaded(hass))
        if runner is None:
            raise ServiceValidationError("Load Insights is still loading; try again once it has")
        if runner._profiler is not None or runner._window is not None:
            raise ServiceValidationError("A profile is already running; wait for its report in the log")
        if call.data.get("seconds"):
            runner.profile_seconds(int(call.data["seconds"]))
        else:
            runner.profile_passes(int(call.data.get("passes", 10)))

    # Renamed entities: gathered for a few seconds - a rename tool changes
    # dozens at once - then followed in one options change per entry, which
    # reloads it once. Registered here rather than per entry so a rename that
    # lands while an entry reloads is not missed.
    pending: dict = {}

    async def _follow() -> None:
        renames = dict(pending)
        pending.clear()
        for entry in hass.config_entries.async_entries(DOMAIN):
            if (rt := loaded(entry)) is not None:
                await rt.runner.async_follow_renames(renames)
                await rt.coordinator.async_follow_renames(renames)
            data, options = follow_renames(dict(entry.data), renames), follow_renames(dict(entry.options), renames)
            if data != dict(entry.data) or options != dict(entry.options):
                _LOGGER.info("Following renamed entities in %s: %s", entry.title, renames)
                hass.config_entries.async_update_entry(entry, data=data, options=options)
        # The Energy dashboard names them too, and Home Assistant leaves it
        # on the old ids. It is the user's dashboard, so it is asked in
        # Repairs rather than changed here (2026-09-29).
        await async_dashboard_renamed(hass, renames)

    flush = Debouncer(hass, _LOGGER, cooldown=RENAME_SETTLE_S, immediate=False, function=_follow)

    @callback
    def _renamed(event) -> None:
        old, new = event.data.get("old_entity_id"), event.data.get("entity_id")
        if event.data.get("action") != "update" or not old or not new or old == new:
            return
        for k, v in list(pending.items()):   # renamed twice before the flush: a to b to c
            if v == old:
                pending[k] = new
        pending[old] = new
        hass.async_create_task(flush.async_call())

    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _renamed)
    hass.services.async_register(DOMAIN, SERVICE_RESET_DETECTION, _reset_detection)
    hass.services.async_register(DOMAIN, SERVICE_NAME_LOAD, _name_load)
    hass.services.async_register(DOMAIN, SERVICE_BACKFILL_STATISTICS, _backfill_statistics)
    hass.services.async_register(DOMAIN, SERVICE_PROFILE_PASSES, _profile_passes)
    return True


# (old key, new key) of the SOC planning entities, 2026-12-11: the target became the Max SOC
PLAN_RENAMES = (("soc_target", "max_soc"), ("soc_minimum", "min_soc"))


@callback
def _chargers(hass: HomeAssistant, site: SiteModel) -> list[str]:
    """The Energy dashboard devices that are EV chargers: their energy sensor
    belongs to a Load Juggler charger entry or to the ocpp integration, by the
    entity's own entry or its device's. No name hints: a wrong match would
    silently take a real load out of the Max SOC."""
    ents, devs = er.async_get(hass), dr.async_get(hass)
    ids = {e.entry_id for e in hass.config_entries.async_entries(JUGGLER_DOMAIN)
           if e.data.get(JUGGLER_DEVICE_TYPE, JUGGLER_EVSE) == JUGGLER_EVSE}
    ids |= {e.entry_id for e in hass.config_entries.async_entries(OCPP_DOMAIN)}
    out = []
    for d in site.devices:
        ent = ents.async_get(d.energy)
        if ent is None:
            continue
        dev = devs.async_get(ent.device_id) if ent.device_id else None
        if ent.config_entry_id in ids or (dev is not None and ids & set(dev.config_entries)):
            out.append(d.energy)
    return out


@callback
def _migrate_plan(hass: HomeAssistant, entry: ConfigEntry, site: SiteModel) -> dict:
    """The SOC planning as of 2026-12-11 (the owner): the target and minimum
    entities take their new keys with their history (an entity id renamed in
    the registry keeps its recorder rows), "Not in the house forecast" moves
    into "Left out of Max SOC", and every charger not ticked there before is
    ticked once - remembered, so one the owner unticks stays unticked.
    Returns the options to store."""
    registry = er.async_get(hass)
    for old, new in PLAN_RENAMES:
        eid = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{old}")
        if eid is None or registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{new}"):
            continue
        new_eid = eid[: -len(old)] + new if eid.endswith(f"_{old}") else eid    # an id the owner chose stays
        if new_eid != eid and registry.async_get(new_eid) is not None:
            new_eid = eid
        registry.async_update_entity(eid, new_unique_id=f"{entry.entry_id}_{new}", new_entity_id=new_eid)
    options = dict(entry.options)
    out_max = list(options.get(CONF_PLAN_EXCLUDE_MAX) or [])
    for e in options.pop(CONF_FORECAST_EXCLUDE, None) or []:
        if e not in out_max:
            out_max.append(e)
    seeded = list(options.get(CONF_PLAN_CHARGERS_SEEDED) or [])
    for e in _chargers(hass, site):
        if e not in seeded:
            seeded.append(e)
            if e not in out_max:
                out_max.append(e)
    if out_max or CONF_PLAN_EXCLUDE_MAX in options:
        options[CONF_PLAN_EXCLUDE_MAX] = out_max
    if seeded:
        options[CONF_PLAN_CHARGERS_SEEDED] = seeded
    return options


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    moved = _migrate_plan(hass, entry, SiteModel.from_prefs((await async_get_manager(hass)).data))
    moved = migrate_inputs(moved)
    if moved != dict(entry.options):
        # before the update listener exists, so this does not reload
        hass.config_entries.async_update_entry(entry, options=moved)
    coordinator = InsightsCoordinator(hass, entry)
    detection = DetectionRunner(hass, entry)
    await detection.async_start()
    # The site device exists before any entity, so the per-device and
    # per-load devices can point at it with via_device_id - the registry's own
    # id. The old tuple form (`via_device`) is deprecated and breaks in
    # 2027.8, and this project is new enough not to inherit that.
    site_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.data.get(CONF_NAME, DEFAULT_NAME),
        manufacturer="Load Insights",
        model="Site",
        # wherever the grid meter lives, rather than floating unassigned
        suggested_area=_area_of_the_meter(hass, SiteModel.from_prefs((await async_get_manager(hass)).data)),
    )
    entry.runtime_data = RuntimeData(coordinator, detection, site_device.id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.options_seen = dict(entry.options)
    entry.async_on_unload(entry.add_update_listener(_async_options_changed))
    _prune_empty_devices(hass, entry)
    # The first forecast reads weeks of statistics and fits every device, and
    # Home Assistant's start waited on it every time ("Waiting for
    # integrations to complete setup: load_insights"). The entities exist
    # already and show unavailable until it lands; a background task, so the
    # start does not wait on it either. A failure is logged and the next
    # quarter hour tries again, where setup used to be retried (2026-09-29).
    entry.async_create_background_task(hass, coordinator.async_refresh(), f"{DOMAIN} first forecast")
    return True


@callback
def _area_of_the_meter(hass: HomeAssistant, site: SiteModel) -> str | None:
    """The area the grid import meter sits in, if it has one - the closest
    thing this integration has to a physical location. From the dashboard
    rather than the first refresh, which setup no longer waits for."""
    areas = ar.async_get(hass)
    for stat_id in site.grid_import:
        place = area_id(hass, stat_id)
        area = areas.async_get_area(place) if place else None
        if area:
            return area.name
    return None


@callback
def _prune_empty_devices(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop our devices that no longer hold an entity.

    A device a metered thing used to have - one removed from the Energy
    dashboard, or one left behind when the layout changed - lingers in the
    registry with nothing in it, and Home Assistant does not clear it. This
    runs after the platforms, so every entity that should exist does.
    """
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if er.async_entries_for_device(entities, device.id, include_disabled_entities=True):
            continue
        # only drops the device when this entry was the last one on it
        devices.async_update_device(device.id, remove_config_entry_id=entry.entry_id)


async def async_remove_config_entry_device(hass: HomeAssistant, entry: ConfigEntry, device) -> bool:
    """Let a device be deleted from the UI - the answer is always yes.

    Its entities come back on the next reload if the thing still exists, so
    deleting one is a way to tidy, never a way to lose anything.
    """
    return True


async def _async_options_changed(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """A changed input is a different model: reload rather than patch - except a change to the
    planning sliders' options alone (PLAN_LIVE_KEYS), which only re-plans: a slider must not restart
    the detector each time it moves (the owner, 2026-12-11)."""
    coordinator = entry.runtime_data.coordinator
    old, new = coordinator.options_seen, dict(entry.options)
    changed = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
    coordinator.options_seen = new
    if changed and changed <= PLAN_LIVE_KEYS:
        coordinator.async_replan()
        return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.coordinator.async_shutdown()
        await entry.runtime_data.runner.async_stop()
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    from .autonaming import async_remove_dashboard
    await async_remove_dashboard(hass, entry.entry_id)
