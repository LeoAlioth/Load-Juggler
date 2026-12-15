"""The SOC planning as of 2026-12-11 (the owner): the target and minimum entities take their
new keys with their entity ids renamed (so the recorder keeps their history), "Not in the
house forecast" moves into "Left out of Max SOC", and chargers are ticked there once."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "dev" / "tests" / "insights"))
import custom_components.dynamic_ocpp_evse.insights as I  # noqa: E402

DOMAIN = "load_insights"


class _Entities:
    def __init__(self, rows):
        self.rows = dict(rows)            # entity_id -> SimpleNamespace(unique_id, device_id, config_entry_id)
        self.updates = []

    def async_get_entity_id(self, domain, platform, unique_id):
        return next((e for e, r in self.rows.items() if getattr(r, "unique_id", None) == unique_id
                     and e.startswith(domain + ".")), None)

    def async_get(self, eid):
        return self.rows.get(eid)

    def async_update_entity(self, eid, new_unique_id, new_entity_id):
        self.updates.append((eid, new_unique_id, new_entity_id))
        r = self.rows.pop(eid)
        r.unique_id = new_unique_id
        self.rows[new_entity_id] = r


def _setup(monkeypatch, entities, devices, juggler=(), ocpp=()):
    # monkeypatch: restored after the test, so the fakes never reach later tests in the same run
    monkeypatch.setattr(I, "er", SimpleNamespace(async_get=lambda hass: entities))
    monkeypatch.setattr(I, "dr", SimpleNamespace(async_get=lambda hass: SimpleNamespace(async_get=devices.get)))
    by_domain = {I.DOMAIN: list(juggler), I.OCPP_DOMAIN: list(ocpp)}
    return SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda d: by_domain.get(d, [])))


def _site(*energies):
    return SimpleNamespace(devices=[SimpleNamespace(energy=e) for e in energies])


def _row(unique_id=None, device_id=None, config_entry_id=None):
    return SimpleNamespace(unique_id=unique_id, device_id=device_id, config_entry_id=config_entry_id)


def test_the_target_and_minimum_entities_move_to_their_new_keys_and_ids(monkeypatch):
    ents = _Entities({"sensor.garage_home_soc_target": _row("e1_soc_target"),
                      "sensor.my_own_name": _row("e1_soc_minimum")})
    hass = _setup(monkeypatch, ents, {})
    entry = SimpleNamespace(entry_id="e1", options={})
    I._migrate_plan(hass, entry, _site())
    assert ("sensor.garage_home_soc_target", "e1_max_soc", "sensor.garage_home_max_soc") in ents.updates
    assert ("sensor.my_own_name", "e1_min_soc", "sensor.my_own_name") in ents.updates     # an id the owner chose stays
    I._migrate_plan(hass, entry, _site())               # again: nothing left to move
    assert len(ents.updates) == 2


def test_the_old_list_moves_to_the_max_soc_and_chargers_are_ticked_once(monkeypatch):
    ents = _Entities({"sensor.ev_charger_energy": _row(device_id="d_lj"),
                      "sensor.wallbox_energy": _row(device_id="d_ocpp"),
                      "sensor.pump_energy": _row(device_id="d_pump"),
                      "sensor.boiler_energy": _row(config_entry_id="lj_tank")})
    devices = {"d_lj": SimpleNamespace(config_entries={"lj_evse"}), "d_ocpp": SimpleNamespace(config_entries={"oc1"}),
               "d_pump": SimpleNamespace(config_entries={"shelly"})}
    juggler = [SimpleNamespace(entry_id="lj_evse", data={}),                       # no device_type: a charger
               SimpleNamespace(entry_id="lj_tank", data={"device_type": "hot_water_tank"})]
    hass = _setup(monkeypatch, ents, devices, juggler, [SimpleNamespace(entry_id="oc1")])
    site = _site("sensor.ev_charger_energy", "sensor.wallbox_energy", "sensor.pump_energy", "sensor.boiler_energy")
    entry = SimpleNamespace(entry_id="e1", options={"forecast_exclude": ["sensor.pump_energy"]})
    out = I._migrate_plan(hass, entry, site)
    assert "forecast_exclude" not in out
    assert out["plan_exclude_max"] == ["sensor.pump_energy", "sensor.ev_charger_energy", "sensor.wallbox_energy"]
    assert out["plan_chargers_seeded"] == ["sensor.ev_charger_energy", "sensor.wallbox_energy"]
    assert "plan_exclude_min" not in out
    # the owner unticks the wallbox: it stays unticked
    entry.options = {**out, "plan_exclude_max": ["sensor.pump_energy", "sensor.ev_charger_energy"]}
    again = I._migrate_plan(hass, entry, site)
    assert again["plan_exclude_max"] == ["sensor.pump_energy", "sensor.ev_charger_energy"]
