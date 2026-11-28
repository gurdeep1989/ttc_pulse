from datetime import datetime, timezone

from conftest import SNAPSHOT_KEY, SNAPSHOT_TS
from feeds import add_trip_update, feed
from ttc_schemas import parse_trip_updates

# The trips feed has its own header timestamp: 1795656539, one second before vehicles.
FEED_TS = datetime(2026, 11, 26, 1, 28, 59, tzinfo=timezone.utc)


def parse(raw: bytes):
    return parse_trip_updates(raw, snapshot_ts=SNAPSHOT_TS, snapshot_key=SNAPSHOT_KEY)


def test_added_trip_from_real_feed_becomes_one_event_per_stop(trips_raw):
    # Entity "1" in the sample: an added (NEW) trip with 3 stop predictions, no vehicle.
    events = [e for e in parse(trips_raw).events if e.trip_id == "-188290760"]

    common = {
        "schema_version": 1,
        "trip_id": "-188290760",
        "route_id": "600",
        "vehicle_id": None,
        "trip_schedule_relationship": "NEW",
        "schedule_relationship": "SCHEDULED",
        "feed_ts": FEED_TS,
        "snapshot_ts": SNAPSHOT_TS,
        "snapshot_key": SNAPSHOT_KEY,
    }
    assert [e.model_dump() for e in events] == [
        {**common, "event_id": "-188290760:1:1795656539", "stop_sequence": 1, "stop_id": "18804",
         "predicted_arrival_ts": None,
         "predicted_departure_ts": datetime(2026, 11, 25, 18, 27, 3, tzinfo=timezone.utc)},
        {**common, "event_id": "-188290760:2:1795656539", "stop_sequence": 2, "stop_id": "18738",
         "predicted_arrival_ts": datetime(2026, 11, 25, 21, 5, 3, tzinfo=timezone.utc),
         "predicted_departure_ts": None},
        {**common, "event_id": "-188290760:3:1795656539", "stop_sequence": 3, "stop_id": "18804",
         "predicted_arrival_ts": datetime(2026, 11, 26, 2, 21, 3, tzinfo=timezone.utc),
         "predicted_departure_ts": None},
    ]


def test_every_stop_prediction_in_real_feed_is_valid(trips_raw):
    result = parse(trips_raw)

    assert len(result.events) == 24792
    assert result.invalid == []
    assert len({e.event_id for e in result.events}) == 24792


def test_no_data_stop_has_no_predicted_times():
    msg = feed()
    add_trip_update(msg, "a", stops=[{"stop_sequence": 4, "stop_id": "S4", "no_data": True}])

    (event,) = parse(msg.SerializeToString()).events

    assert event.schedule_relationship == "NO_DATA"
    assert event.predicted_arrival_ts is None
    assert event.predicted_departure_ts is None


def test_vehicle_id_is_carried_when_present():
    msg = feed()
    add_trip_update(msg, "a", vehicle_id="4410",
                    stops=[{"stop_sequence": 1, "stop_id": "S1", "arrival": 1795656600}])

    (event,) = parse(msg.SerializeToString()).events

    assert event.vehicle_id == "4410"


def test_stop_without_stop_id_is_invalid_but_other_stops_are_kept():
    msg = feed()
    add_trip_update(msg, "trip-a", stops=[
        {"stop_sequence": 1, "stop_id": "S1", "arrival": 1795656600},
        {"stop_sequence": 2, "arrival": 1795656700},
    ])

    result = parse(msg.SerializeToString())

    assert [e.stop_sequence for e in result.events] == [1]
    (bad,) = result.invalid
    assert bad.source == "trip_updates"
    assert bad.entity_id == "trip-a"
    assert "stop_id" in bad.error


def test_stop_without_stop_sequence_is_invalid():
    msg = feed()
    add_trip_update(msg, "trip-c", stops=[{"stop_id": "S1", "arrival": 1795656600}])

    result = parse(msg.SerializeToString())

    assert result.events == []
    assert "stop_sequence" in result.invalid[0].error


def test_trip_without_route_id_is_invalid():
    msg = feed()
    add_trip_update(msg, "trip-b", route_id=None,
                    stops=[{"stop_sequence": 1, "stop_id": "S1", "arrival": 1795656600}])

    result = parse(msg.SerializeToString())

    assert result.events == []
    assert "route_id" in result.invalid[0].error
