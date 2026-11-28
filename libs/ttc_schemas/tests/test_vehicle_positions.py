from datetime import datetime, timezone

import pytest

from conftest import SNAPSHOT_KEY, SNAPSHOT_TS
from feeds import add_vehicle, feed
from ttc_schemas import FeedDecodeError, parse_vehicle_positions

FEED_TS = datetime(2026, 11, 26, 1, 29, 0, tzinfo=timezone.utc)


def parse(raw: bytes):
    return parse_vehicle_positions(raw, snapshot_ts=SNAPSHOT_TS, snapshot_key=SNAPSHOT_KEY)


def by_vehicle(result, vehicle_id):
    return next(e for e in result.events if e.vehicle_id == vehicle_id)


def test_in_service_vehicle_from_real_feed(vehicles_raw):
    # Entity "3" in the sample, values read by hand from the protobuf dump.
    event = by_vehicle(parse(vehicles_raw), "3639")

    assert event.model_dump() == {
        "schema_version": 1,
        "event_id": "3639:1795656517",
        "vehicle_id": "3639",
        "trip_id": "90210020",
        "route_id": "165",
        "latitude": pytest.approx(43.7647),
        "longitude": pytest.approx(-79.5457458),
        "bearing": 74.0,
        "speed": 0.0,
        "current_stop_sequence": 1,
        "current_status": "STOPPED_AT",
        "stop_id": "6326",
        "occupancy_status": "EMPTY",
        "vehicle_ts": datetime(2026, 11, 26, 1, 28, 37, tzinfo=timezone.utc),
        "feed_ts": FEED_TS,
        "snapshot_ts": SNAPSHOT_TS,
        "snapshot_key": SNAPSHOT_KEY,
    }


def test_out_of_service_vehicle_has_no_trip_fields(vehicles_raw):
    # Entity "1": no trip, no stop info, but still a position.
    event = by_vehicle(parse(vehicles_raw), "3640")

    assert event.trip_id is None
    assert event.route_id is None
    assert event.current_stop_sequence is None
    assert event.current_status is None
    assert event.stop_id is None
    assert event.vehicle_ts == datetime(2026, 11, 26, 1, 28, 34, tzinfo=timezone.utc)


def test_every_vehicle_in_real_feed_is_valid_and_unique(vehicles_raw):
    result = parse(vehicles_raw)

    assert len(result.events) == 1696
    assert result.invalid == []
    assert len({e.event_id for e in result.events}) == 1696


def test_missing_occupancy_is_none_not_a_default():
    msg = feed()
    add_vehicle(msg, "a", occupancy=False)

    (event,) = parse(msg.SerializeToString()).events

    assert event.occupancy_status is None


def test_vehicle_without_timestamp_goes_to_invalid():
    msg = feed()
    add_vehicle(msg, "good", vehicle_id="4001")
    add_vehicle(msg, "bad", vehicle_id="4002", timestamp=None)

    result = parse(msg.SerializeToString())

    assert [e.vehicle_id for e in result.events] == ["4001"]
    (bad,) = result.invalid
    assert bad.source == "vehicle_positions"
    assert bad.entity_id == "bad"
    assert bad.snapshot_key == SNAPSHOT_KEY
    assert "timestamp" in bad.error


def test_vehicle_without_position_goes_to_invalid():
    msg = feed()
    add_vehicle(msg, "bad", position=False)

    result = parse(msg.SerializeToString())

    assert result.events == []
    assert result.invalid[0].entity_id == "bad"
    assert "position" in result.invalid[0].error


def test_corrupt_bytes_raise_feed_decode_error():
    with pytest.raises(FeedDecodeError):
        parse(b"<html>503 Service Unavailable</html>")


def test_feed_without_header_timestamp_raises_instead_of_using_1970():
    msg = feed()
    msg.header.ClearField("timestamp")
    add_vehicle(msg, "a")

    with pytest.raises(FeedDecodeError, match="timestamp"):
        parse(msg.SerializeToString())
