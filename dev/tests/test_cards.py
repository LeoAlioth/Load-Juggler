"""The dashboard cards: served from /dynamic_ocpp_evse/<file>, kept as Lovelace resources."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from custom_components.dynamic_ocpp_evse import cards


class _Resources:
    def __init__(self, items):
        self.items = items
        self.created = []
        self.updated = []

    async def async_get_info(self):
        return {}

    def async_items(self):
        return self.items

    async def async_create_item(self, data):
        self.created.append(data)

    async def async_update_item(self, item_id, data):
        self.updated.append((item_id, data))


def _hass(resources, tmp_path):
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    async def run(fn, *args):
        return fn(*args)

    hass = SimpleNamespace(
        data={LOVELACE_DATA: SimpleNamespace(resource_mode="storage", resources=resources)},
        http=SimpleNamespace(async_register_static_paths=AsyncMock()),
        async_add_executor_job=run,
    )
    return hass


def test_all_three_cards_ship_in_the_one_frontend_folder():
    folder = cards.FOLDER
    assert cards.CARD_FILES == (
        "load-juggler-priorities-card.js",
        "load-insights-card.js",
        "load-insights-forecast-card.js",
    )
    for name in cards.CARD_FILES:
        assert (folder / name).is_file(), name


async def test_each_card_is_served_under_load_juggler_and_kept_a_resource(tmp_path):
    res = _Resources([])
    hass = _hass(res, tmp_path)
    await cards.async_register_cards(hass, cards.CARD_FILES)
    paths = hass.http.async_register_static_paths.call_args.args[0]
    assert [p.url_path for p in paths] == [f"/dynamic_ocpp_evse/{n}" for n in cards.CARD_FILES]
    urls = [c["url"] for c in res.created]
    assert [u.split("?")[0] for u in urls] == [f"/dynamic_ocpp_evse/{n}" for n in cards.CARD_FILES]
    assert all("?v=" in u and len(u.split("?v=")[1]) == 10 for u in urls)


async def test_an_existing_resource_is_updated_not_duplicated(tmp_path):
    res = _Resources([{"id": "r1", "url": "/dynamic_ocpp_evse/load-insights-card.js?v=old", "type": "module"}])
    hass = _hass(res, tmp_path)
    await cards.async_register_cards(hass, ("load-insights-card.js",))
    assert res.created == []
    assert res.updated and res.updated[0][0] == "r1"
