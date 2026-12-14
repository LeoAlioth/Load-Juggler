"""The inverter merge at the import (3.0.0, spec 4.3): two descriptions of one inverter become one when they
give the same house figure over the last days' 5-minute statistics."""

from custom_components.dynamic_ocpp_evse.migration_inverters import (
    agree, apply_insights_description, house_rows, pair, same_point,
)


def test_agree_needs_a_day_of_rows():
    a = {str(i): 1000.0 for i in range(287)}
    assert agree(a, dict(a)) is False


def test_agree_at_two_percent():
    a = {str(i): 1000.0 for i in range(300)}
    assert agree(a, {k: 1019.0 for k in a}) and not agree(a, {k: 1021.0 for k in a})


def test_load_port_and_grid_plus_output_give_the_same_house():
    # Dom: Load Juggler reads the Deye's load port as an output whose input is the grid (the house hangs off it);
    # Load Insights reads the inverter's own output beside the grid (parallel). Same house, row by row.
    stats = {"sensor.load_l1": {"t1": 1800.0, "t2": 2000.0}, "sensor.out_l1": {"t1": 1000.0, "t2": 1500.0}}
    grid = {"t1": 800.0, "t2": 500.0}
    port = house_rows({"power_a": "sensor.load_l1", "topology": "series"}, stats, grid, 230)
    out = house_rows({"power_a": "sensor.out_l1", "topology": "parallel"}, stats, grid, 230)
    assert port == out == {"t1": 1800.0, "t2": 2000.0}


def test_amps_become_watts_by_the_voltage():
    rows = house_rows({"current_a": "sensor.i", "topology": "series"}, {"sensor.i": {"t": 10.0}}, {}, 230)
    assert rows == {"t": 2300.0}


def test_a_row_missing_a_reading_is_left_out():
    rows = house_rows({"power_a": "sensor.a", "power_b": "sensor.b", "topology": "series"},
                      {"sensor.a": {"t1": 1.0, "t2": 1.0}, "sensor.b": {"t1": 1.0}}, {}, 230)
    assert rows == {"t1": 2.0}


def test_pair_only_with_only_else_by_device():
    assert pair([{"device": "x"}], ["e1"], lambda e: "y") == [({"device": "x"}, "e1")]
    got = pair([{"device": "d1"}, {"device": "d3"}], ["e1", "e2"], {"e1": "d2", "e2": "d1"}.get)
    assert got == [({"device": "d1"}, "e2"), ({"device": "d3"}, None)]


def test_same_point():
    own = {"inverter_output_phase_a_entity_id": "sensor.se_i_a"}
    assert same_point(own, {"current_a": "sensor.se_i_a", "voltage_a": "sensor.se_v_a"})
    assert not same_point(own, {"power_a": "sensor.other"})


def test_apply_insights_description_writes_output_and_topology():
    out = apply_insights_description({"x": 1, "insights_readings": {}}, {"power_a": "sensor.o", "topology": "series"})
    assert out["inverter_output_phase_a_entity_id"] == "sensor.o" and out["inverter_input_is_grid"] is True
    assert out["x"] == 1 and "insights_readings" not in out
