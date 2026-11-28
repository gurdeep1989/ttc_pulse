"""Contract tests: events -> Arrow tables for the raw Iceberg tables (spec §5.2, §13)."""

import pytest

from conftest import SNAPSHOT_KEY, SNAPSHOT_TS
from feeds import add_alert, feed
from ttc_schemas import (
    Alert,
    TripUpdate,
    VehiclePosition,
    parse_alerts,
    parse_trip_updates,
    parse_vehicle_positions,
    to_arrow_table,
)

KW = {"snapshot_ts": SNAPSHOT_TS, "snapshot_key": SNAPSHOT_KEY}


@pytest.mark.parametrize(
    "model, parser, raw_fixture",
    [
        (VehiclePosition, parse_vehicle_positions, "vehicles_raw"),
        (TripUpdate, parse_trip_updates, "trips_raw"),
        (Alert, parse_alerts, "alerts_raw"),
    ],
)
def test_real_events_round_trip_through_arrow_unchanged(model, parser, raw_fixture, request):
    events = parser(request.getfixturevalue(raw_fixture), **KW).events

    table = to_arrow_table(model, events)

    assert table.num_rows == len(events)
    assert table.to_pylist() == [e.model_dump() for e in events]


def test_alert_active_periods_round_trip():
    msg = feed()
    add_alert(msg, "A1", periods=[(1795656000, None), (None, 1795659600)])
    events = parse_alerts(msg.SerializeToString(), **KW).events

    table = to_arrow_table(Alert, events)

    assert table.to_pylist() == [e.model_dump() for e in events]


@pytest.mark.parametrize(
    "model, required",
    [
        (VehiclePosition, {"schema_version", "event_id", "vehicle_id", "latitude", "longitude",
                           "vehicle_ts", "feed_ts", "snapshot_ts", "snapshot_key"}),
        (TripUpdate, {"schema_version", "event_id", "trip_id", "route_id", "stop_sequence",
                      "stop_id", "schedule_relationship", "trip_schedule_relationship",
                      "feed_ts", "snapshot_ts", "snapshot_key"}),
        (Alert, {"schema_version", "event_id", "alert_id", "cause", "effect", "active_periods",
                 "informed_routes", "informed_stops", "feed_ts", "snapshot_ts",
                 "snapshot_key"}),
    ],
)
def test_only_optional_fields_are_nullable(model, required):
    schema = to_arrow_table(model, []).schema

    assert {f.name for f in schema if not f.nullable} == required


def test_empty_batch_gives_empty_table_with_all_columns():
    table = to_arrow_table(VehiclePosition, [])

    assert table.num_rows == 0
    assert table.column_names[:3] == ["schema_version", "event_id", "vehicle_id"]
    assert len(table.column_names) == 17


def test_timestamps_are_utc_microseconds():
    schema = to_arrow_table(TripUpdate, []).schema

    assert str(schema.field("predicted_arrival_ts").type) == "timestamp[us, tz=UTC]"
