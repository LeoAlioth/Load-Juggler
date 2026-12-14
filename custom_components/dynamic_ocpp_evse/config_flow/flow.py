"""Load Juggler - the config flow handler: everything up to a created entry.

``LoadJugglerConfigFlow`` drives initial setup: the hub, inverter, group and
per-device-type creation steps, OCPP charger discovery, and the legacy
hub-inverter import. The forms come from ``schemas.py``; the normalizers,
auto-detection and OCPP capability probes the steps lean on come from
``helpers.py``, shared with the options flow. Editing an entry afterwards is
``options.py``.

The three one-page load types (plug, hot-water tank, power station) run on the
shared ``_async_create_load_page``; the hub, inverter and EVSE wizards are
hand-written, each being a chain with its own routing.
"""
import voluptuous as vol
from typing import Any
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.device_registry import async_get as async_get_device_registry
from homeassistant.helpers.entity_registry import async_get as async_get_entity_registry
from homeassistant.helpers.selector import selector
from ..const import (
    CONF_EVSE_DC_OFF_CURRENT,
    CONF_CHARGER_L2_PHASE,
    CONF_CHARGER_L3_PHASE,
    DEVICE_TYPE_ROOM_THERMOSTAT,
    CONF_BATTERY_POWER_ENTITY_ID,
    CONF_BATTERY_SOC_ENTITY_ID,
    CONF_BATTERY_CAPACITY_ENTITY_ID,
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_VOLTAGE_ENTITY_ID,
    CONF_CHARGER_ID,
    CONF_LOAD_PRIORITY,
    CONF_CHARGE_LIMIT_ENTITY_ID,
    CONF_CIRCUIT_GROUP_CURRENT_LIMIT,
    CONF_CIRCUIT_GROUP_MEMBERS,
    CONF_CLIMATE_ENTITY_ID,
    CONF_DEVICE_TYPE,
    CONF_ENTITY_ID,
    CONF_HUB_ENTRY_ID,
    CONF_INVERTER_OUTPUT_PHASE_A_ENTITY_ID,
    CONF_MAX_CURRENT_ENTITY_ID,
    CONF_MIN_CURRENT_ENTITY_ID,
    CONF_NAME,
    CONF_OCPP_DEVICE_ID,
    CONF_PHASE_A_CURRENT_ENTITY_ID,
    CONF_PHASE_B_CURRENT_ENTITY_ID,
    CONF_PHASE_C_CURRENT_ENTITY_ID,
    CONF_PLUG_POWER_MONITOR_ENTITY_ID,
    CONF_PLUG_SWITCH_ENTITY_ID,
    CONF_SOC_LIMIT_ENTITY_IDS,
    CONF_GRID_CHARGE_ENTITY_IDS,
    CONF_SOC_LIMIT_NORMAL_ENTITY_ID,
    CONF_SOLAR_PRODUCTION_ENTITY_ID,
    CONF_STATION_CHARGE_SPEED_ENTITY_ID,
    CONF_STATION_RESERVE_ENTITY_ID,
    CONF_UPDATE_FREQUENCY,
    DEFAULT_CIRCUIT_GROUP_CURRENT_LIMIT,
    DEFAULT_UPDATE_FREQUENCY,
    DEVICE_TYPE_EVSE,
    DEVICE_TYPE_GROUP,
    DEVICE_TYPE_HOT_WATER_TANK,
    DEVICE_TYPE_INVERTER,
    DEVICE_TYPE_PLUG,
    DEVICE_TYPE_POWER_STATION,
    DEVICE_TYPE_SG_READY,
    DEVICE_TYPE_VARIABLE_LOAD,
    DOMAIN,
    ENTRY_TYPE,
    ENTRY_TYPE_LOAD,
    ENTRY_TYPE_GROUP,
    ENTRY_TYPE_HUB,
    ENTRY_TYPE_INVERTER,
    ENTRY_TYPE_DETECTION,
    ENTRY_TYPE_FORECASTS,
    FIELD_OCPP_DEVICE,
    CONF_INVERTER_FEATURES,
    INVERTER_FEATURE_BATTERY,
    INVERTER_FEATURE_BATTERY_CONTROL,
    INVERTER_FEATURE_SOLAR,
)
from ..const.sg_ready import CONF_SG_RELAY_1_ENTITY_ID, CONF_SG_RELAY_2_ENTITY_ID
from ..detection_patterns import PHASE_PATTERNS, PLUG_POWER_MONITOR
from ..helpers import (
    HUB_INVERTER_IMPORT_FIELDS,
    legacy_topology_to_input,
    strip_hub_inverter_fields,
    detect_charge_rate_unit,
    get_entry_value,
    infer_inverter_features,
    strip_unfeatured_inverter_options,
    prettify_name,
    validate_charger_settings,
)
from .helpers import (
    normalize_dc_off_current,
    _BATTERY_UNIT_MAP,
    _GRID_ENTITY_KEYS,
    _PACING_ENTITY_KEYS,
    _PACING_UNIT_MAP,
    _GRID_UNIT_MAP,
    _INVERTER_ENTITY_KEYS,
    _INVERTER_AC_UNIT_MAP,
    _LOGGER,
    _PLUG_ENTITY_KEYS,
    _SOLAR_UNIT_MAP,
    _STATION_ENTITY_KEYS,
    _TANK_ENTITY_KEYS,
    _SG_READY_ENTITY_KEYS,
    _VL_ENTITY_KEYS,
    _auto_detect_entity,
    _check_variable_load,
    _compose_entry_title,
    _detect_meter_value_interval,
    _check_power_window,
    _energy_site,
    _entity_registry_ids,
    _fill_empty,
    _fill_hidden_legs,
    _grid_meter_suggestion,
    _hub_phase_count,
    _inverter_suggestions,
    _load_options,
    _normalize_list,
    _normalize_inverter_power_caps,
    _normalize_optional_inputs,
    _same_device_fill,
    _validate_entity_units,
    _write_control_unit_map,
    _validate_inverter_features,
    _validate_inverter_input,
)
from ..ocpp_discovery import (
    ocpp_charger_for_device,
    ocpp_entry_fields,
    scan_ocpp_chargers,
)
from ..registry import get_inverters_for_hub
from .groups import CONFIG as CONFIG_GROUPS
from .options import LoadJugglerOptionsFlow
from .sections import SectionedFlowMixin
from .schemas import (
    _charger_current_schema,
    _charger_info_schema,
    _charger_timing_schema,
    _hot_water_tank_schema,
    _hub_grid_schema,
    _identity_fields,
    _build_inverter_battery_schema,
    _build_inverter_control_schema,
    _plug_schema,
    _power_station_schema,
    _sg_ready_schema,
    _variable_load_schema,
    _inverter_config_schema,
    _inverter_features_schema,
    _num,
)


# The "what to add" choices that hang off an existing hub, by device type.
_DEVICE_TYPE_BY_SETUP_TYPE = {
    "evse": DEVICE_TYPE_EVSE,
    "plug": DEVICE_TYPE_PLUG,
    "tank": DEVICE_TYPE_HOT_WATER_TANK,
    "room": DEVICE_TYPE_ROOM_THERMOSTAT,
    "station": DEVICE_TYPE_POWER_STATION,
    "sg_ready": DEVICE_TYPE_SG_READY,
    "variable_load": DEVICE_TYPE_VARIABLE_LOAD,
    "group": DEVICE_TYPE_GROUP,
    "inverter": DEVICE_TYPE_INVERTER,
    # the two Insights parts (3.0.0) - entry types of their own, chosen here like a device
    ENTRY_TYPE_DETECTION: ENTRY_TYPE_DETECTION,
    ENTRY_TYPE_FORECASTS: ENTRY_TYPE_FORECASTS,
}

# What charger_info lists as found, from the selected charger's payload.
_DETECTED_ENTITY_LABELS = (
    ("OCPP Device ID", "device_id"),
    ("Current Import", "current_import_entity"),
    ("Current Import L1", "current_import_l1_entity"),
    ("Current Import L2", "current_import_l2_entity"),
    ("Current Import L3", "current_import_l3_entity"),
    ("Current Offered", "current_offered_entity"),
    ("Power Offered", "power_offered_entity"),
    ("Power Import", "power_import_entity"),
)


class LoadJugglerConfigFlow(SectionedFlowMixin, config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Load Juggler."""

    GROUPS = CONFIG_GROUPS
    VERSION = 3
    MINOR_VERSION = 1

    def __init__(self):
        self._data = {}
        self._discovered_chargers = []
        self._selected_charger = None
        self._entity_cache = None
        self._suggest: dict | None = None

    async def _inverter_suggest(self) -> dict:
        """What the Energy dashboard offers this new inverter, worked out
        once per flow (_inverter_suggestions)."""
        if self._suggest is None:
            self._suggest = _inverter_suggestions(
                self.hass,
                await _energy_site(self.hass),
                first=not get_inverters_for_hub(
                    self.hass, self._data.get(CONF_HUB_ENTRY_ID)
                ),
            )
        return self._suggest

    def _get_entity_registry_ids(self) -> list[str]:
        """The auto-detection candidates, scanned once per flow."""
        if self._entity_cache is None:
            self._entity_cache = _entity_registry_ids(self.hass)
        return self._entity_cache

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Initial step: choose what to add - hub, EVSE, smart load, group, inverter."""
        errors: dict[str, str] = {}

        # Check if any hubs exist
        hubs = self._get_hub_entries()

        if user_input is not None:
            setup_type = user_input.get("setup_type")
            if setup_type == "hub":
                return await self.async_step_hub_info()
            if setup_type in (ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS) and hubs:
                if any(e.data.get(ENTRY_TYPE) == setup_type for e in self.hass.config_entries.async_entries(DOMAIN)):
                    return self.async_abort(reason=f"already_configured_{setup_type}")
                if not (await _energy_site(self.hass)).has_sources:
                    return self.async_abort(reason="no_energy_dashboard")
            if setup_type in _DEVICE_TYPE_BY_SETUP_TYPE:
                if not hubs:
                    errors["base"] = "no_hub_configured"
                else:
                    self._data[CONF_DEVICE_TYPE] = _DEVICE_TYPE_BY_SETUP_TYPE[setup_type]
                    return await self.async_step_select_hub()

        # Build options based on existing hubs
        options = [
            {"value": "hub", "label": "Configure Home Electrical System (Hub)"},
        ]
        if hubs:
            options.append({"value": "evse", "label": "Add OCPP Charger (EVSE)"})
            options.append({"value": "plug", "label": "Add Smart Outlet / Relay"})
            options.append({"value": "tank", "label": "Add Hot Water Tank"})
            options.append({"value": "room", "label": "Add Room Thermostat (heater or heat pump)"})
            options.append(
                {"value": "station", "label": "Add Portable Power Station"}
            )
            options.append(
                {"value": "sg_ready", "label": "Add SG Ready Device (Heat Pump)"}
            )
            options.append(
                {"value": "variable_load", "label": "Add Variable Load (setpoint in A or W)"}
            )
            options.append(
                {"value": "inverter", "label": "Add Inverter / Home Battery"}
            )
            options.append(
                {"value": "group", "label": "Add Circuit Group (Shared Breaker)"}
            )
            options.append({"value": ENTRY_TYPE_DETECTION, "label": "Add Load Detection (Insights)"})
            options.append({"value": ENTRY_TYPE_FORECASTS, "label": "Add Forecasts (Insights)"})

        data_schema = vol.Schema(
            {
                vol.Required(
                    "setup_type", default="hub" if not hubs else "evse"
                ): selector({"select": {"options": options, "mode": "list"}})
            }
        )

        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors, last_step=False
        )

    def _get_hub_entries(self) -> list:
        """Get all hub config entries."""
        return [
            entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if entry.data.get(ENTRY_TYPE) == ENTRY_TYPE_HUB
        ]

    def _get_load_entries(self) -> list:
        """Get all load config entries."""
        return [
            entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if entry.data.get(ENTRY_TYPE) == ENTRY_TYPE_LOAD
        ]

    # ==================== HUB CONFIGURATION STEPS ====================

    def _check_entity_id(self, data: dict, errors: dict) -> None:
        """Flag an entity-id prefix another Load Juggler entry already uses."""
        entity_id = data.get(CONF_ENTITY_ID)
        if entity_id and any(
            entry.data.get(CONF_ENTITY_ID) == entity_id
            for entry in self.hass.config_entries.async_entries(DOMAIN)
        ):
            errors[CONF_ENTITY_ID] = "entity_id_in_use"

    def _create(self, title: str, static: dict) -> config_entries.FlowResult:
        """Create the entry: ``static`` is its data half, everything else
        collected in ``self._data`` its editable options."""
        return self.async_create_entry(
            title=title,
            data=static,
            options={k: v for k, v in self._data.items() if k not in static},
        )

    async def async_step_hub_info(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Hub step 1: Basic info (name and entity_id)."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._data.update(user_input)
            self._check_entity_id(self._data, errors)
            if not errors:
                self._data[ENTRY_TYPE] = ENTRY_TYPE_HUB
                return await self.async_step_hub_grid()

        data_schema = vol.Schema(
            dict(
                _identity_fields(
                    self._data, "Site Load Management", "lj_site_load_management"
                )
            )
        )

        return self.async_show_form(
            step_id="hub_info", data_schema=data_schema, errors=errors, last_step=False
        )

    async def async_step_hub_grid(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Hub step 2: grid, electrical and site policy - creates the entry.

        A NEW hub carries no hardware of its own: inverters, batteries, PV
        production sensors and PV forecast sources all live on Inverter
        entries added afterwards ("Add Inverter / Home Battery"). What stays
        here is the grid connection plus the site-wide policy applied to
        whatever fleet those entries form.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = _normalize_optional_inputs(
                user_input, _GRID_ENTITY_KEYS + _PACING_ENTITY_KEYS
            )
            _validate_entity_units(
                self.hass, user_input, _GRID_UNIT_MAP | _PACING_UNIT_MAP, errors
            )
            if not errors:
                self._data.update(user_input)
                return self._create(
                    self._data.get(CONF_NAME),
                    {
                        CONF_NAME: self._data.get(CONF_NAME),
                        CONF_ENTITY_ID: self._data.get(CONF_ENTITY_ID),
                        ENTRY_TYPE: ENTRY_TYPE_HUB,
                    },
                )
            return self.async_show_form(
                step_id="hub_grid",
                data_schema=_hub_grid_schema(self.hass, user_input),
                errors=errors,
                last_step=True,
            )

        try:
            # A complete set of phases from one pattern set, in the meter's
            # watts where it has them; else the phases one meter has
            entity_ids = self._get_entity_registry_ids()
            ct_detected = _same_device_fill(self.hass, entity_ids, PHASE_PATTERNS)

            # The Energy dashboard names the grid meter: its device's readings,
            # and whether the dashboard declares them inverted, win over the
            # guess; without a usable meter the detection stands.
            defaults = _grid_meter_suggestion(self.hass, await _energy_site(self.hass))
            if CONF_PHASE_A_CURRENT_ENTITY_ID not in defaults:
                defaults.update({
                    CONF_PHASE_A_CURRENT_ENTITY_ID: ct_detected["phase_a"],
                    CONF_PHASE_B_CURRENT_ENTITY_ID: ct_detected["phase_b"],
                    CONF_PHASE_C_CURRENT_ENTITY_ID: ct_detected["phase_c"],
                })
            data_schema = _hub_grid_schema(self.hass, defaults)

        except Exception as e:
            _LOGGER.error("Error in async_step_hub_grid: %s", e, exc_info=True)
            errors["base"] = "unknown"
            data_schema = vol.Schema({})

        return self.async_show_form(
            step_id="hub_grid", data_schema=data_schema, errors=errors, last_step=True
        )

    # ==================== LOAD CONFIGURATION STEPS ====================

    async def async_step_integration_discovery(
        self, discovery_info: dict[str, Any]
    ) -> config_entries.FlowResult:
        """Handle integration discovery of OCPP chargers."""
        # Store discovery info. The payload is a scan_ocpp_chargers() dict (see
        # __init__._discover_and_notify_chargers), so every entity key the
        # manual flow stores is carried through to the created entry - a
        # discovered charger must not end up with None for its per-phase
        # current/power entities just because it came in through discovery.
        self._data[CONF_HUB_ENTRY_ID] = discovery_info["hub_entry_id"]
        # Its ha_device_id (the HA device-registry UUID) is for the
        # charger_info device picker only - never stored, and never handed to
        # an ocpp service.
        self._selected_charger = {
            **discovery_info,
            "id": discovery_info["charger_id"],
            "name": discovery_info["charger_name"],
        }

        # Set unique ID to prevent duplicate discoveries
        await self.async_set_unique_id(
            f"{DOMAIN}_charger_{discovery_info['charger_id']}"
        )
        self._abort_if_unique_id_configured()

        # Show confirmation form
        self.context["title_placeholders"] = {"name": self._selected_charger["name"]}
        return await self.async_step_charger_info()

    async def _route_after_hub_selection(self) -> config_entries.FlowResult:
        """Route to the device type's first step once the hub is known."""
        first_step = {
            DEVICE_TYPE_PLUG: self.async_step_plug_config,
            DEVICE_TYPE_HOT_WATER_TANK: self.async_step_hot_water_tank_config,
            DEVICE_TYPE_ROOM_THERMOSTAT: self.async_step_room_thermostat_config,
            DEVICE_TYPE_POWER_STATION: self.async_step_power_station_config,
            DEVICE_TYPE_SG_READY: self.async_step_sg_ready_config,
            DEVICE_TYPE_VARIABLE_LOAD: self.async_step_variable_load_config,
            DEVICE_TYPE_GROUP: self.async_step_group_config,
            DEVICE_TYPE_INVERTER: self.async_step_inverter_features,
            ENTRY_TYPE_DETECTION: self.async_step_insights_part,
            ENTRY_TYPE_FORECASTS: self.async_step_insights_part,
        }.get(self._data.get(CONF_DEVICE_TYPE), self.async_step_discover_chargers)
        return await first_step()

    async def async_step_select_hub(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Load step 1: Select which hub to add the load to."""
        errors: dict[str, str] = {}
        hubs = self._get_hub_entries()

        if user_input is not None:
            self._data[CONF_HUB_ENTRY_ID] = user_input["hub_entry_id"]
            return await self._route_after_hub_selection()

        # If only one hub, skip selection
        if len(hubs) == 1:
            self._data[CONF_HUB_ENTRY_ID] = hubs[0].entry_id
            return await self._route_after_hub_selection()

        hub_options = [
            {"value": entry.entry_id, "label": entry.title} for entry in hubs
        ]

        data_schema = vol.Schema(
            {
                vol.Required("hub_entry_id"): selector(
                    {"select": {"options": hub_options}}
                )
            }
        )

        return self.async_show_form(
            step_id="select_hub",
            data_schema=data_schema,
            errors=errors,
            last_step=False,
        )

    async def _async_create_load_page(
        self,
        user_input: dict[str, Any] | None,
        *,
        step_id: str,
        schema,
        device_type: str,
        type_label: str,
        default_name: str,
        default_entity_id: str,
        defaults: dict[str, Any],
        entity_keys: list[str] | None = None,
        static_keys: tuple = (),
        validate=None,
    ) -> config_entries.FlowResult:
        """Run a one-page load-creation step: name it, configure it, create it.

        Shared by the plug, hot-water-tank and power-station steps, which are
        the same page three times over: name and entity_id on top of the
        device's own fields, and a submit that checks the entity_id is free and
        splits what was collected into the static ``data`` half (identity, type,
        hub and the entities the device is defined by - ``static_keys``) and the
        editable ``options`` half (everything else).

        The EVSE charger does NOT use this - it comes with a discovery step and
        a three-page wizard. ``validate`` adds device-specific checks.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            self._data.update(_normalize_optional_inputs(user_input, entity_keys))

            name = self._data.get(CONF_NAME, default_name)
            self._check_entity_id(self._data, errors)
            if validate is not None and not errors:
                validate(self._data, errors)
            if not errors:
                return self._create(
                    _compose_entry_title(name, type_label),
                    {
                        CONF_ENTITY_ID: self._data.get(CONF_ENTITY_ID, default_entity_id),
                        CONF_NAME: name,
                        ENTRY_TYPE: ENTRY_TYPE_LOAD,
                        CONF_DEVICE_TYPE: device_type,
                        CONF_HUB_ENTRY_ID: self._data.get(CONF_HUB_ENTRY_ID),
                        **{key: self._data.get(key) for key in static_keys},
                    },
                )

        # Name + entity_id fields, then the device's own schema. self._data is
        # merged last so a validation-error re-show keeps the user's input.
        form_defaults = {**defaults, **self._data}
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    **dict(_identity_fields(form_defaults, default_name, default_entity_id)),
                    **schema(form_defaults).schema,
                }
            ),
            errors=errors,
            last_step=True,
        )

    async def async_step_plug_config(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Smart load configuration step."""
        return await self._async_create_load_page(
            user_input,
            step_id="plug_config",
            schema=_plug_schema,
            device_type=DEVICE_TYPE_PLUG,
            type_label="Smart Load",
            default_name="Smart Load",
            default_entity_id="lj_smart_load",
            defaults={
                CONF_LOAD_PRIORITY: len(self._get_load_entries()) + 1,
                CONF_PLUG_POWER_MONITOR_ENTITY_ID: _auto_detect_entity(
                    self._get_entity_registry_ids(), PLUG_POWER_MONITOR
                ),
            },
            entity_keys=_PLUG_ENTITY_KEYS,
            static_keys=(CONF_PLUG_SWITCH_ENTITY_ID,),
        )

    async def async_step_hot_water_tank_config(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Hot water tank configuration step."""
        return await self._async_create_load_page(
            user_input,
            step_id="hot_water_tank_config",
            schema=_hot_water_tank_schema,
            device_type=DEVICE_TYPE_HOT_WATER_TANK,
            type_label="Hot Water Tank",
            default_name="Hot Water Tank",
            default_entity_id="lj_hot_water_tank",
            defaults={CONF_LOAD_PRIORITY: len(self._get_load_entries()) + 1},
            entity_keys=_TANK_ENTITY_KEYS,
            static_keys=(CONF_CLIMATE_ENTITY_ID,),
        )

    async def async_step_room_thermostat_config(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Room thermostat configuration step: the tank's page for a room's heater."""
        return await self._async_create_load_page(
            user_input,
            step_id="room_thermostat_config",
            schema=_hot_water_tank_schema,
            device_type=DEVICE_TYPE_ROOM_THERMOSTAT,
            type_label="Room Thermostat",
            default_name="Room Thermostat",
            default_entity_id="lj_room_thermostat",
            defaults={CONF_LOAD_PRIORITY: len(self._get_load_entries()) + 1},
            entity_keys=_TANK_ENTITY_KEYS,
            static_keys=(CONF_CLIMATE_ENTITY_ID,),
        )

    async def async_step_sg_ready_config(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """SG Ready heat pump configuration step."""
        return await self._async_create_load_page(
            user_input,
            step_id="sg_ready_config",
            schema=_sg_ready_schema,
            device_type=DEVICE_TYPE_SG_READY,
            type_label="SG Ready Heat Pump",
            default_name="SG Ready Heat Pump",
            default_entity_id="lj_sg_ready_heat_pump",
            defaults={CONF_LOAD_PRIORITY: len(self._get_load_entries()) + 1},
            entity_keys=_SG_READY_ENTITY_KEYS,
            static_keys=(CONF_SG_RELAY_1_ENTITY_ID, CONF_SG_RELAY_2_ENTITY_ID),
        )

    async def async_step_variable_load_config(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Variable Load configuration step (JUG-30): one page, every entity optional."""
        hub_phases = _hub_phase_count(self.hass, self._data.get(CONF_HUB_ENTRY_ID))
        return await self._async_create_load_page(
            user_input,
            step_id="variable_load_config",
            schema=lambda defaults: _variable_load_schema(defaults, hub_phases),
            device_type=DEVICE_TYPE_VARIABLE_LOAD,
            type_label="Variable Load",
            default_name="Variable Load",
            default_entity_id="lj_variable_load",
            defaults={CONF_LOAD_PRIORITY: len(self._get_load_entries()) + 1},
            entity_keys=_VL_ENTITY_KEYS,
            validate=lambda data, errors: _check_variable_load(data, errors, hub_phases),
        )

    async def async_step_power_station_config(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Portable power station configuration step."""
        return await self._async_create_load_page(
            user_input,
            step_id="power_station_config",
            schema=_power_station_schema,
            device_type=DEVICE_TYPE_POWER_STATION,
            type_label="Power Station",
            default_name="Power Station",
            default_entity_id="lj_power_station",
            defaults={CONF_LOAD_PRIORITY: len(self._get_load_entries()) + 1},
            entity_keys=_STATION_ENTITY_KEYS,
            static_keys=(
                CONF_STATION_CHARGE_SPEED_ENTITY_ID,
                CONF_STATION_RESERVE_ENTITY_ID,
            ),
            validate=_check_power_window,
        )

    # ==================== CIRCUIT GROUP CONFIGURATION STEPS ====================

    async def async_step_group_config(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Circuit group step 1: Name and current limit."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._data.update(user_input)
            self._check_entity_id(self._data, errors)
            if not errors:
                return await self.async_step_group_members()

        data_schema = vol.Schema(
            dict(
                [
                    *_identity_fields(self._data, "Circuit Group", "lj_circuit_group"),
                    _num(
                        CONF_CIRCUIT_GROUP_CURRENT_LIMIT, self._data,
                        DEFAULT_CIRCUIT_GROUP_CURRENT_LIMIT, 1, 100, 1, "A",
                        required=True,
                    ),
                ]
            )
        )

        return self.async_show_form(
            step_id="group_config",
            data_schema=data_schema,
            errors=errors,
            last_step=False,
        )

    async def async_step_group_members(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Circuit group step 2: Select member loads."""
        errors: dict[str, str] = {}

        if user_input is not None:
            selected = user_input.get(CONF_CIRCUIT_GROUP_MEMBERS, [])
            if not selected:
                errors["base"] = "no_members_selected"
            else:
                self._data[CONF_CIRCUIT_GROUP_MEMBERS] = selected

                group_name = self._data.get(CONF_NAME, "Circuit Group")
                group_entity_id = self._data.get(CONF_ENTITY_ID, "lj_circuit_group")

                static_data = {
                    CONF_ENTITY_ID: group_entity_id,
                    CONF_NAME: group_name,
                    ENTRY_TYPE: ENTRY_TYPE_GROUP,
                    CONF_DEVICE_TYPE: DEVICE_TYPE_GROUP,
                    CONF_HUB_ENTRY_ID: self._data.get(CONF_HUB_ENTRY_ID),
                }
                options_data = {
                    CONF_CIRCUIT_GROUP_CURRENT_LIMIT: self._data.get(
                        CONF_CIRCUIT_GROUP_CURRENT_LIMIT,
                        DEFAULT_CIRCUIT_GROUP_CURRENT_LIMIT,
                    ),
                    CONF_CIRCUIT_GROUP_MEMBERS: selected,
                }

                return self.async_create_entry(
                    title=group_name,
                    data=static_data,
                    options=options_data,
                )

        load_options = _load_options(self.hass, self._data.get(CONF_HUB_ENTRY_ID))
        if not load_options:
            errors["base"] = "no_loads_available"

        data_schema = vol.Schema(
            {
                vol.Required(CONF_CIRCUIT_GROUP_MEMBERS): selector(
                    {
                        "select": {
                            "options": load_options,
                            "multiple": True,
                            "mode": "list",
                        }
                    }
                ),
            }
        )

        return self.async_show_form(
            step_id="group_members",
            data_schema=data_schema,
            errors=errors,
            last_step=True,
        )

    # ==================== INVERTER CONFIGURATION STEPS ====================

    def _inverter_features(self) -> list:
        return list(self._data.get(CONF_INVERTER_FEATURES) or [])

    async def async_step_inverter_features(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Inverter step 0: what this inverter has.

        The declared features decide which of the pages after this one are
        shown at all - a PV-only string inverter never sees a battery page,
        and never stores a battery cap it does not have.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            _normalize_list(user_input, CONF_INVERTER_FEATURES)
            _validate_inverter_features(user_input, errors)
            if not errors:
                self._data.update(user_input)
                return await self.async_step_inverter_config()

        defaults = {**self._data, **(user_input or {})}
        if user_input is None:  # first show only: what was typed always wins
            suggested = await self._inverter_suggest()
            defaults = _fill_empty(
                defaults,
                {k: v for k, v in suggested.items() if k == CONF_INVERTER_FEATURES},
            )
        return self.async_show_form(
            step_id="inverter_features",
            data_schema=_inverter_features_schema(defaults),
            errors=errors,
            last_step=False,
        )

    async def _async_after_inverter_config(self) -> config_entries.FlowResult:
        features = self._inverter_features()
        if INVERTER_FEATURE_BATTERY in features:
            return await self.async_step_inverter_battery()
        return await self._async_create_inverter_entry()

    async def _async_after_inverter_battery(self) -> config_entries.FlowResult:
        if INVERTER_FEATURE_BATTERY_CONTROL in self._inverter_features():
            return await self.async_step_inverter_control()
        return await self._async_create_inverter_entry()

    async def async_step_inverter_config(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Inverter step 1: name, capacity, output and input - and the PV
        sensors when the solar feature is declared."""
        errors: dict[str, str] = {}
        features = self._inverter_features()

        if user_input is not None:
            user_input = _normalize_optional_inputs(
                user_input,
                _INVERTER_ENTITY_KEYS
                + (
                    [CONF_SOLAR_PRODUCTION_ENTITY_ID]
                    if INVERTER_FEATURE_SOLAR in features
                    else []
                ),
            )
            _validate_entity_units(
                self.hass,
                user_input,
                _INVERTER_AC_UNIT_MAP | _SOLAR_UNIT_MAP,
                errors,
            )
            _validate_inverter_input(
                self.hass, None, self._data.get(CONF_HUB_ENTRY_ID), user_input, errors
            )
            self._check_entity_id(user_input, errors)
            if not errors:
                self._data.update(user_input)
                return await self._async_after_inverter_config()

        defaults = {**self._data, **(user_input or {})}
        if user_input is None:  # first show only: what was typed always wins
            suggested = await self._inverter_suggest()
            defaults = _fill_empty(
                defaults,
                {
                    k: v
                    for k, v in suggested.items()
                    if k == CONF_SOLAR_PRODUCTION_ENTITY_ID
                },
            )
        data_schema = vol.Schema(
            dict(
                [
                    *_identity_fields(defaults, "Inverter", "lj_inverter"),
                    *_inverter_config_schema(self.hass, defaults, features),
                ]
            )
        )

        return self.async_show_form(
            step_id="inverter_config",
            data_schema=data_schema,
            errors=errors,
            last_step=False,
        )

    async def async_step_inverter_battery(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Inverter step 2: the battery behind this inverter (all optional) -
        creates the entry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = _normalize_optional_inputs(
                user_input,
                [
                    CONF_BATTERY_SOC_ENTITY_ID,
                    CONF_BATTERY_POWER_ENTITY_ID,
                    CONF_BATTERY_CAPACITY_ENTITY_ID,
                ],
            )
            _validate_entity_units(self.hass, user_input, _BATTERY_UNIT_MAP, errors)
            if not errors:
                self._data.update(user_input)
                return await self._async_after_inverter_battery()

        defaults = {**self._data, **(user_input or {})}
        if user_input is None:  # first show only: what was typed always wins
            suggested = await self._inverter_suggest()
            defaults = _fill_empty(
                defaults,
                {
                    k: v
                    for k, v in suggested.items()
                    if k
                    in (
                        CONF_BATTERY_POWER_ENTITY_ID,
                        CONF_BATTERY_SOC_ENTITY_ID,
                        CONF_BATTERY_CAPACITY_KWH,
                    )
                },
            )
        data_schema = vol.Schema(dict(_build_inverter_battery_schema(self.hass, defaults)))
        return self.async_show_form(
            step_id="inverter_battery",
            data_schema=data_schema,
            errors=errors,
            last_step=False,
        )

    async def async_step_inverter_control(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Inverter step 3: optional battery write-control - creates the entry.

        Skip it (submit empty) to keep the inverter advisory: the recommended
        charge limit is still published as a sensor, Load Juggler just doesn't
        write it anywhere.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = _normalize_optional_inputs(
                user_input,
                [
                    CONF_CHARGE_LIMIT_ENTITY_ID,
                    CONF_BATTERY_VOLTAGE_ENTITY_ID,
                    CONF_SOC_LIMIT_NORMAL_ENTITY_ID,
                ],
            )
            _normalize_list(user_input, CONF_SOC_LIMIT_ENTITY_IDS)
            _normalize_list(user_input, CONF_GRID_CHARGE_ENTITY_IDS)
            _validate_entity_units(
                self.hass, user_input, _write_control_unit_map(user_input), errors
            )
            if not errors:
                self._data.update(user_input)
                return await self._async_create_inverter_entry()

        data_schema = vol.Schema(
            dict(
                _build_inverter_control_schema(
                    self.hass, {**self._data, **(user_input or {})}
                )
            )
        )
        return self.async_show_form(
            step_id="inverter_control",
            data_schema=data_schema,
            errors=errors,
            last_step=True,
        )

    async def _async_create_inverter_entry(self) -> config_entries.FlowResult:
        """Create the inverter entry from what the pages collected.

        Reached from whichever page is the last one the declared features
        show; the keys of every undeclared section are cleared first so the
        entry carries nothing it did not ask for.
        """
        _normalize_inverter_power_caps(self._data)
        strip_unfeatured_inverter_options(self._data, self._inverter_features())
        name = self._data.get(CONF_NAME, "Inverter")
        # The hub's entity gating (battery sliders/switch, forecast
        # sensors) depends on which inverter entries exist - nothing
        # reloads a hub when a child appears, so schedule it here.
        # Only when the hub is actually loaded: reloading a not-yet-
        # loaded entry raises, and during startup it reloads anyway.
        hub_entry_id = self._data.get(CONF_HUB_ENTRY_ID)
        hub_entry = (
            self.hass.config_entries.async_get_entry(hub_entry_id)
            if hub_entry_id
            else None
        )
        if (
            hub_entry is not None
            and hub_entry.state is config_entries.ConfigEntryState.LOADED
        ):
            self.hass.async_create_task(
                self.hass.config_entries.async_reload(hub_entry_id)
            )

        return self._create(
            _compose_entry_title(name, "Inverter"),
            {
                CONF_NAME: name,
                CONF_ENTITY_ID: self._data.get(CONF_ENTITY_ID),
                ENTRY_TYPE: ENTRY_TYPE_INVERTER,
                CONF_DEVICE_TYPE: DEVICE_TYPE_INVERTER,
                CONF_HUB_ENTRY_ID: self._data.get(CONF_HUB_ENTRY_ID),
            },
        )

    def _imported_inverter_name(self, imported: dict) -> str:
        """Name the auto-created entry after the hardware it represents.

        The hub's own name makes a poor inverter name ("Site Load Management
        Inverter"), so look at the device behind the first hardware entity
        being imported - usually the inverter's integration device, which is
        already called something like "Deye Hybrid" or "SolarEdge SE17K".
        Falls back to plain "Inverter", the same default the manual flow uses.
        """
        entity_registry = async_get_entity_registry(self.hass)
        device_registry = async_get_device_registry(self.hass)
        for key in (
            CONF_INVERTER_OUTPUT_PHASE_A_ENTITY_ID,
            CONF_BATTERY_SOC_ENTITY_ID,
            CONF_BATTERY_POWER_ENTITY_ID,
            CONF_SOLAR_PRODUCTION_ENTITY_ID,
        ):
            entity_id = imported.get(key)
            if not entity_id:
                continue
            registry_entry = entity_registry.async_get(entity_id)
            if registry_entry is None or not registry_entry.device_id:
                continue
            device = device_registry.async_get(registry_entry.device_id)
            if device is None:
                continue
            device_name = device.name_by_user or device.name
            if device_name:
                return prettify_name(device_name)
        return "Inverter"

    async def async_step_import(
        self, import_data: dict[str, Any]
    ) -> config_entries.FlowResult:
        """Auto-import of a hub's legacy inverter/battery/PV fields onto a
        standalone inverter entry - awaited by _setup_hub_entry before the
        hub's platforms are set up, so the engine never sees a hub with them.

        Runs whenever such a field is still on the hub. When the hub's
        inverter entry already exists, the newly-found fields are merged into
        it rather than creating a second one.

        Idempotency: the unique_id makes a duplicate entry impossible, and the
        hub is blanked BEFORE the already-configured abort - so a restart
        between entry creation and blanking still converges.
        """
        if "legacy" in import_data:
            # 3.0.0: one entry of the old dynamic_ocpp_evse / load_insights domains, already in the 3.1
            # shape (migration.py); created as it is, under its old unique id where it had one
            legacy = import_data["legacy"]
            if legacy.get("unique_id"):
                await self.async_set_unique_id(legacy["unique_id"])
                self._abort_if_unique_id_configured()
            return self.async_create_entry(title=legacy["title"], data=legacy["data"], options=legacy["options"])
        hub_entry_id = import_data.get("hub_entry_id")
        hub_entry = (
            self.hass.config_entries.async_get_entry(hub_entry_id)
            if hub_entry_id
            else None
        )
        if hub_entry is None:
            return self.async_abort(reason="entry_not_found")

        unique_id = f"{hub_entry_id}_inverter_import"
        await self.async_set_unique_id(unique_id)

        # Snapshot the legacy fields, then blank the hub - in this order, and
        # before the duplicate check, so every path leaves the hub clean.
        imported = {
            key: get_entry_value(hub_entry, key, None)
            for key in HUB_INVERTER_IMPORT_FIELDS
        }
        imported = {k: v for k, v in imported.items() if v is not None}
        # The legacy wiring topology becomes the inverter's input setting
        # (this entry is created at the current version, so no migration runs
        # on it).
        legacy_topology_to_input(self.hass, hub_entry_id, None, imported)
        strip_hub_inverter_fields(self.hass, hub_entry)
        # The imported entry declares what the legacy fields say it has, and
        # carries nothing for the rest (a hub with battery caps but no battery
        # entity had no battery).
        imported_features = infer_inverter_features(imported)
        imported[CONF_INVERTER_FEATURES] = imported_features
        strip_unfeatured_inverter_options(imported, imported_features)

        # An entry from an earlier import round already represents this
        # hardware - merge the fields this round found onto it. Existing
        # values win: the user may have edited them on the inverter since.
        existing = next(
            (
                entry
                for entry in self.hass.config_entries.async_entries(DOMAIN)
                if entry.unique_id == unique_id
            ),
            None,
        )
        if existing is not None:
            merged = {**imported, **existing.options}
            if merged.get(CONF_INVERTER_FEATURES) is None:
                merged[CONF_INVERTER_FEATURES] = infer_inverter_features(merged)
            if merged != dict(existing.options):
                _LOGGER.info(
                    "Moved leftover hub fields (%s) onto the existing inverter "
                    "entry %s",
                    ", ".join(sorted(imported)) or "none",
                    existing.title,
                )
                self.hass.config_entries.async_update_entry(existing, options=merged)
            return self.async_abort(reason="already_configured")

        hub_name = hub_entry.data.get(CONF_NAME, hub_entry.title)
        hub_prefix = hub_entry.data.get(CONF_ENTITY_ID, "lj_hub")
        name = self._imported_inverter_name(imported)
        static_data = {
            CONF_NAME: name,
            CONF_ENTITY_ID: f"{hub_prefix}_inverter",
            ENTRY_TYPE: ENTRY_TYPE_INVERTER,
            CONF_DEVICE_TYPE: DEVICE_TYPE_INVERTER,
            CONF_HUB_ENTRY_ID: hub_entry_id,
            "imported_from_hub": True,
        }
        _LOGGER.info(
            "Imported legacy hub inverter/battery config of %s into a new "
            "inverter entry '%s' (%s)",
            hub_name,
            name,
            ", ".join(sorted(imported)) or "no fields",
        )
        return self.async_create_entry(
            title=_compose_entry_title(name, "Inverter"),
            data=static_data,
            options=imported,
        )

    # ==================== EVSE CHARGER CONFIGURATION STEPS ====================

    async def async_step_discover_chargers(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Charger step 2: Discover OCPP chargers."""
        errors: dict[str, str] = {}

        # Find OCPP devices
        self._discovered_chargers = scan_ocpp_chargers(self.hass)

        if not self._discovered_chargers:
            errors["base"] = "no_ocpp_chargers_found"
            return self.async_show_form(
                step_id="discover_chargers",
                data_schema=vol.Schema({}),
                errors=errors,
                last_step=True,
            )

        if user_input is not None:
            selected_charger_id = user_input.get("charger")
            self._selected_charger = next(
                (c for c in self._discovered_chargers
                 if c["id"] == selected_charger_id),
                None,
            )
            if self._selected_charger is not None:
                return await self.async_step_charger_info()
            # Selected charger is no longer among the discovered set (it
            # disappeared between rendering and submitting the form). Re-show
            # the form rather than proceeding with _selected_charger = None,
            # which would crash the downstream steps.
            errors["base"] = "charger_not_found"

        charger_options = [
            {"value": charger["id"], "label": charger["name"]}
            for charger in self._discovered_chargers
        ]

        data_schema = vol.Schema(
            {
                vol.Required("charger"): selector(
                    {"select": {"options": charger_options}}
                )
            }
        )

        return self.async_show_form(
            step_id="discover_chargers",
            data_schema=data_schema,
            errors=errors,
            last_step=False,
        )

    async def async_step_charger_info(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Charger step 3a: Name, entity ID, priority, and the OCPP device."""
        errors: dict[str, str] = {}

        if user_input is not None:
            user_input = dict(user_input)
            # The picker is flow-only: what the entry stores is the charge point
            # id the picked device resolves to, never its registry UUID.
            picked_device = user_input.pop(FIELD_OCPP_DEVICE, None)
            self._data.update(user_input)

            if picked_device:
                resolved = ocpp_charger_for_device(self.hass, picked_device)
                if resolved is None:
                    errors[FIELD_OCPP_DEVICE] = "ocpp_device_not_usable"
                else:
                    # Everything about the charger's OCPP side follows the
                    # picked device - charge point id and every sensor entity,
                    # from the same derivation the discovery scan uses. Only
                    # "id" stays put: the discovery unique_id and
                    # CONF_CHARGER_ID were already claimed on it.
                    self._selected_charger = {
                        **self._selected_charger,
                        **resolved,
                        "id": self._selected_charger["id"],
                    }
                    self._data[CONF_OCPP_DEVICE_ID] = resolved["device_id"]

            self._check_entity_id(self._data, errors)
            if not errors:
                return await self.async_step_charger_current()

        existing_loads = self._get_load_entries()
        next_priority = len(existing_loads) + 1

        data_schema = _charger_info_schema(
            {
                CONF_NAME: self._data.get(
                    CONF_NAME, self._selected_charger["name"]
                ),
                CONF_ENTITY_ID: self._data.get(
                    CONF_ENTITY_ID, f"lj_{self._selected_charger['id']}"
                ),
                CONF_LOAD_PRIORITY: self._data.get(
                    CONF_LOAD_PRIORITY, next_priority
                ),
                FIELD_OCPP_DEVICE: self._selected_charger.get("ha_device_id"),
            }
        )

        detected_entities = [
            f"{label}: {self._selected_charger[key]}"
            for label, key in _DETECTED_ENTITY_LABELS
            if self._selected_charger.get(key)
        ]
        entities_text = "\n- ".join(detected_entities) if detected_entities else "None"

        return self.async_show_form(
            step_id="charger_info",
            data_schema=data_schema,
            errors=errors,
            description_placeholders={
                "charger_name": self._selected_charger["name"],
                "detected_entities": entities_text,
            },
            last_step=False,
        )

    async def async_step_charger_current(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Charger step 3b: Current limits and phase mapping."""
        errors: dict[str, str] = {}
        hub_phases = _hub_phase_count(self.hass, self._data.get(CONF_HUB_ENTRY_ID))

        if user_input is not None:
            # A leg the form omitted is unused - not whatever an earlier
            # (refused) submit left in the pending data.
            self._data.update({CONF_CHARGER_L2_PHASE: None, CONF_CHARGER_L3_PHASE: None})
            self._data.update(user_input)
            if CONF_EVSE_DC_OFF_CURRENT not in user_input:
                self._data[CONF_EVSE_DC_OFF_CURRENT] = None  # cleared: left as it is
            normalize_dc_off_current(self._data)
            _fill_hidden_legs(self._data, hub_phases)
            validate_charger_settings(self._data, errors)
            if errors:
                return self.async_show_form(
                    step_id="charger_current",
                    data_schema=_charger_current_schema(
                        self._data, hub_phases=hub_phases
                    ),
                    errors=errors,
                    last_step=False,
                )

            return await self.async_step_charger_timing()

        data_schema = _charger_current_schema({}, hub_phases=hub_phases)

        return self.async_show_form(
            step_id="charger_current",
            data_schema=data_schema,
            errors=errors,
            last_step=False,
        )

    async def async_step_charger_timing(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Charger step 3c: Units and timing configuration (final - creates entry)."""
        errors: dict[str, str] = {}

        # The OCPP device ID may have been edited on the charger_info step
        # (the timing step has no such field), so it lives in self._data.
        # Fall back to the detected value from discovery.
        detected_device_id = (
            self._selected_charger.get("device_id")
            if self._selected_charger
            else None
        )
        ocpp_device_id = self._data.get(CONF_OCPP_DEVICE_ID) or detected_device_id

        # Detect charger capabilities via OCPP
        detected_unit = await detect_charge_rate_unit(self.hass, ocpp_device_id)
        detected_interval = await _detect_meter_value_interval(
            self.hass, ocpp_device_id
        )

        if user_input is not None:
            self._data.update(user_input)

            self._data[ENTRY_TYPE] = ENTRY_TYPE_LOAD
            self._data[CONF_CHARGER_ID] = self._selected_charger["id"]
            # The whole OCPP side in one write, through the shared mapping the
            # options charger page goes through too. Then the charge point id
            # resolved above (user pick or detected) wins over the payload's,
            # which is what makes an edit on charger_info stick.
            ocpp_fields = {
                **ocpp_entry_fields(self._selected_charger),
                CONF_OCPP_DEVICE_ID: ocpp_device_id,
            }
            self._data.update(ocpp_fields)

            # Use user-provided name/entity_id from charger_info step
            charger_name = self._data.get(CONF_NAME, self._selected_charger["name"])
            charger_entity_id = self._data.get(
                CONF_ENTITY_ID, f"lj_{self._selected_charger['id']}"
            )
            self._data[CONF_MIN_CURRENT_ENTITY_ID] = (
                f"number.{charger_entity_id}_min_current"
            )
            self._data[CONF_MAX_CURRENT_ENTITY_ID] = (
                f"number.{charger_entity_id}_max_current"
            )

            # The charger's identity and its OCPP side are static; the rest
            # is editable.
            return self._create(
                _compose_entry_title(charger_name, "Charger"),
                {
                    CONF_ENTITY_ID: charger_entity_id,
                    CONF_NAME: charger_name,
                    ENTRY_TYPE: ENTRY_TYPE_LOAD,
                    CONF_HUB_ENTRY_ID: self._data.get(CONF_HUB_ENTRY_ID),
                    CONF_CHARGER_ID: self._data.get(CONF_CHARGER_ID),
                    **ocpp_fields,
                },
            )

        data_schema = _charger_timing_schema(
            {CONF_UPDATE_FREQUENCY: detected_interval or DEFAULT_UPDATE_FREQUENCY},
            detected_unit=detected_unit,
        )

        return self.async_show_form(
            step_id="charger_timing",
            data_schema=data_schema,
            errors=errors,
            last_step=True,
        )

    async def async_step_insights_part(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """A load detection or forecasts part under the chosen hub: its name, and the forecasts' inputs."""
        from ..insights.config_flow import _INPUT_KEYS, _inputs_schema, _single_weather_entity

        part = self._data[CONF_DEVICE_TYPE]
        default = "Load detection" if part == ENTRY_TYPE_DETECTION else "Forecasts"
        if user_input is not None:
            options = {k: v for k, v in user_input.items() if k in _INPUT_KEYS and v}
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={ENTRY_TYPE: part, CONF_HUB_ENTRY_ID: self._data[CONF_HUB_ENTRY_ID], CONF_NAME: user_input[CONF_NAME]},
                options=options,
            )
        schema = {vol.Required(CONF_NAME, default=default): str}
        if part == ENTRY_TYPE_FORECASTS:
            schema.update(_inputs_schema({"weather_entity": _single_weather_entity(self.hass)}))
        return self.async_show_form(step_id="insights_part", data_schema=vol.Schema(schema))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        """Get the options flow for this handler: an Insights part has its own (3.0.0)."""
        part = config_entry.data.get(ENTRY_TYPE)
        if part in (ENTRY_TYPE_DETECTION, ENTRY_TYPE_FORECASTS):
            from ..insights.config_flow import DetectionOptionsFlow, ForecastsOptionsFlow

            return DetectionOptionsFlow() if part == ENTRY_TYPE_DETECTION else ForecastsOptionsFlow()
        return LoadJugglerOptionsFlow()
