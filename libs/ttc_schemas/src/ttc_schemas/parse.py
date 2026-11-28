"""Turn raw GTFS-Realtime protobuf bytes into typed events (spec §4.2).

Each parse_* function returns a ParseResult: valid events, plus invalid entities
(missing required fields) that callers route to the dead-letter queue.
Bytes that are not a GTFS-Realtime feed at all raise FeedDecodeError.
"""

import hashlib
import json
from datetime import datetime, timezone

from google.protobuf.message import DecodeError
from google.transit import gtfs_realtime_pb2 as g
from pydantic import ValidationError

from .events import ActivePeriod, Alert, InvalidEvent, ParseResult, TripUpdate, VehiclePosition


class FeedDecodeError(ValueError):
    """The bytes could not be read as a usable GTFS-Realtime feed."""


class _MissingField(Exception):
    pass


def _decode(raw: bytes) -> tuple[g.FeedMessage, datetime]:
    msg = g.FeedMessage()
    try:
        msg.ParseFromString(raw)
    except DecodeError as exc:
        raise FeedDecodeError(f"not a GTFS-Realtime feed: {exc}") from exc
    if not msg.header.HasField("timestamp"):
        raise FeedDecodeError("feed header has no timestamp")
    return msg, _utc(msg.header.timestamp)


def _utc(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc)


def _opt(pb, field: str):
    """The field's value if it is set, else None (protobuf would give a default)."""
    return getattr(pb, field) if pb.HasField(field) else None


def _require(pb, field: str, label: str):
    if not pb.HasField(field):
        raise _MissingField(f"missing required field: {label}")
    return getattr(pb, field)


def parse_vehicle_positions(
    raw: bytes, *, snapshot_ts: datetime, snapshot_key: str
) -> ParseResult[VehiclePosition]:
    msg, feed_ts = _decode(raw)
    events: list[VehiclePosition] = []
    invalid: list[InvalidEvent] = []
    for entity in msg.entity:
        if not entity.HasField("vehicle"):
            continue
        try:
            events.append(_vehicle_event(entity.vehicle, feed_ts, snapshot_ts, snapshot_key))
        except (_MissingField, ValidationError) as exc:
            invalid.append(InvalidEvent("vehicle_positions", entity.id, str(exc), snapshot_key))
    return ParseResult(events, invalid)


def _vehicle_event(v, feed_ts, snapshot_ts, snapshot_key) -> VehiclePosition:
    vehicle_id = _require(v.vehicle, "id", "vehicle.vehicle.id")
    vehicle_ts = _require(v, "timestamp", "vehicle.timestamp")
    position = _require(v, "position", "vehicle.position")
    in_service = v.HasField("trip") and bool(v.trip.trip_id)
    status = _opt(v, "current_status")
    occupancy = _opt(v, "occupancy_status")
    return VehiclePosition(
        event_id=f"{vehicle_id}:{vehicle_ts}",
        vehicle_id=vehicle_id,
        trip_id=v.trip.trip_id if in_service else None,
        route_id=_opt(v.trip, "route_id") if in_service else None,
        latitude=position.latitude,
        longitude=position.longitude,
        bearing=_opt(position, "bearing"),
        speed=_opt(position, "speed"),
        current_stop_sequence=_opt(v, "current_stop_sequence"),
        current_status=None if status is None else g.VehiclePosition.VehicleStopStatus.Name(status),
        stop_id=_opt(v, "stop_id"),
        occupancy_status=None if occupancy is None else g.VehiclePosition.OccupancyStatus.Name(occupancy),
        vehicle_ts=_utc(vehicle_ts),
        feed_ts=feed_ts,
        snapshot_ts=snapshot_ts,
        snapshot_key=snapshot_key,
    )


def parse_trip_updates(
    raw: bytes, *, snapshot_ts: datetime, snapshot_key: str
) -> ParseResult[TripUpdate]:
    """One event per stop prediction. A bad trip is rejected whole; a bad stop alone."""
    msg, feed_ts = _decode(raw)
    events: list[TripUpdate] = []
    invalid: list[InvalidEvent] = []

    def reject(entity_id: str, exc: Exception) -> None:
        invalid.append(InvalidEvent("trip_updates", entity_id, str(exc), snapshot_key))

    for entity in msg.entity:
        if not entity.HasField("trip_update"):
            continue
        tu = entity.trip_update
        try:
            trip_id = _require(tu.trip, "trip_id", "trip_update.trip.trip_id")
            route_id = _require(tu.trip, "route_id", "trip_update.trip.route_id")
        except _MissingField as exc:
            reject(entity.id, exc)
            continue
        trip_fields = {
            "trip_id": trip_id,
            "route_id": route_id,
            "vehicle_id": _opt(tu.vehicle, "id"),
            "trip_schedule_relationship": g.TripDescriptor.ScheduleRelationship.Name(
                tu.trip.schedule_relationship
            ),
        }
        for stu in tu.stop_time_update:
            try:
                events.append(_stop_event(stu, trip_fields, feed_ts, snapshot_ts, snapshot_key))
            except (_MissingField, ValidationError) as exc:
                reject(entity.id, exc)
    return ParseResult(events, invalid)


def _stop_event(stu, trip_fields, feed_ts, snapshot_ts, snapshot_key) -> TripUpdate:
    stop_sequence = _require(stu, "stop_sequence", "stop_time_update.stop_sequence")
    stop_id = _require(stu, "stop_id", "stop_time_update.stop_id")
    arrival = _opt(stu.arrival, "time")
    departure = _opt(stu.departure, "time")
    return TripUpdate(
        event_id=f"{trip_fields['trip_id']}:{stop_sequence}:{int(feed_ts.timestamp())}",
        stop_sequence=stop_sequence,
        stop_id=stop_id,
        predicted_arrival_ts=_utc_or_none(arrival),
        predicted_departure_ts=_utc_or_none(departure),
        schedule_relationship=g.TripUpdate.StopTimeUpdate.ScheduleRelationship.Name(
            stu.schedule_relationship
        ),
        feed_ts=feed_ts,
        snapshot_ts=snapshot_ts,
        snapshot_key=snapshot_key,
        **trip_fields,
    )


def parse_alerts(raw: bytes, *, snapshot_ts: datetime, snapshot_key: str) -> ParseResult[Alert]:
    msg, feed_ts = _decode(raw)
    events: list[Alert] = []
    invalid: list[InvalidEvent] = []
    for entity in msg.entity:
        if not entity.HasField("alert"):
            continue
        try:
            events.append(_alert_event(entity.id, entity.alert, feed_ts, snapshot_ts, snapshot_key))
        except ValidationError as exc:
            invalid.append(InvalidEvent("alerts", entity.id, str(exc), snapshot_key))
    return ParseResult(events, invalid)


def _alert_event(alert_id, a, feed_ts, snapshot_ts, snapshot_key) -> Alert:
    periods = [(_opt(p, "start"), _opt(p, "end")) for p in a.active_period]
    content = {
        "cause": g.Alert.Cause.Name(a.cause),
        "effect": g.Alert.Effect.Name(a.effect),
        "header_text": _text(a, "header_text"),
        "description_text": _text(a, "description_text"),
        "informed_routes": _unique(ie.route_id for ie in a.informed_entity if ie.route_id),
        "informed_stops": _unique(ie.stop_id for ie in a.informed_entity if ie.stop_id),
    }
    return Alert(
        event_id=f"{alert_id}:{_content_hash({**content, 'active_periods': periods})}",
        alert_id=alert_id,
        active_periods=[
            ActivePeriod(start_ts=_utc_or_none(start), end_ts=_utc_or_none(end))
            for start, end in periods
        ],
        feed_ts=feed_ts,
        snapshot_ts=snapshot_ts,
        snapshot_key=snapshot_key,
        **content,
    )


def _content_hash(content: dict) -> str:
    """sha1 of the alert's content only (not snapshot or feed times), so an unchanged
    alert gets the same event_id in every snapshot and dedupes."""
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha1(canonical.encode()).hexdigest()


def _utc_or_none(epoch: int | None) -> datetime | None:
    return None if epoch is None else _utc(epoch)


def _text(a, field: str) -> str | None:
    """English translation if there is one, else the first; None when absent."""
    if not a.HasField(field):
        return None
    translations = getattr(a, field).translation
    for t in translations:
        if t.language.lower().startswith("en"):
            return t.text
    return translations[0].text if translations else None


def _unique(values) -> list[str]:
    return list(dict.fromkeys(values))
