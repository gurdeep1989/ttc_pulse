"""Arrow schemas for the raw Iceberg tables (spec §5.2) and event -> table conversion.

The loader appends these tables to Iceberg with PyIceberg. Non-nullable fields
become required Iceberg columns, so they must match the required model fields.
"""

from collections.abc import Sequence

import pyarrow as pa

from .events import Alert, TripUpdate, VehiclePosition

TS = pa.timestamp("us", tz="UTC")  # Iceberg timestamptz is microseconds


def _req(name: str, type_: pa.DataType) -> pa.Field:
    return pa.field(name, type_, nullable=False)


def _opt(name: str, type_: pa.DataType) -> pa.Field:
    return pa.field(name, type_, nullable=True)


_SNAPSHOT_FIELDS = [_req("feed_ts", TS), _req("snapshot_ts", TS), _req("snapshot_key", pa.string())]

VEHICLE_POSITION_SCHEMA = pa.schema([
    _req("schema_version", pa.int32()),
    _req("event_id", pa.string()),
    _req("vehicle_id", pa.string()),
    _opt("trip_id", pa.string()),
    _opt("route_id", pa.string()),
    _req("latitude", pa.float64()),
    _req("longitude", pa.float64()),
    _opt("bearing", pa.float64()),
    _opt("speed", pa.float64()),
    _opt("current_stop_sequence", pa.int32()),
    _opt("current_status", pa.string()),
    _opt("stop_id", pa.string()),
    _opt("occupancy_status", pa.string()),
    _req("vehicle_ts", TS),
    *_SNAPSHOT_FIELDS,
])

TRIP_UPDATE_SCHEMA = pa.schema([
    _req("schema_version", pa.int32()),
    _req("event_id", pa.string()),
    _req("trip_id", pa.string()),
    _req("route_id", pa.string()),
    _opt("vehicle_id", pa.string()),
    _req("stop_sequence", pa.int32()),
    _req("stop_id", pa.string()),
    _opt("predicted_arrival_ts", TS),
    _opt("predicted_departure_ts", TS),
    _req("schedule_relationship", pa.string()),
    _req("trip_schedule_relationship", pa.string()),
    *_SNAPSHOT_FIELDS,
])

ALERT_SCHEMA = pa.schema([
    _req("schema_version", pa.int32()),
    _req("event_id", pa.string()),
    _req("alert_id", pa.string()),
    _req("cause", pa.string()),
    _req("effect", pa.string()),
    _opt("header_text", pa.string()),
    _opt("description_text", pa.string()),
    _req("active_periods", pa.list_(pa.struct([_opt("start_ts", TS), _opt("end_ts", TS)]))),
    _req("informed_routes", pa.list_(pa.string())),
    _req("informed_stops", pa.list_(pa.string())),
    *_SNAPSHOT_FIELDS,
])

SCHEMAS: dict[type, pa.Schema] = {
    VehiclePosition: VEHICLE_POSITION_SCHEMA,
    TripUpdate: TRIP_UPDATE_SCHEMA,
    Alert: ALERT_SCHEMA,
}


def to_arrow_table(model: type, events: Sequence) -> pa.Table:
    """Events of one type -> an Arrow table with that type's raw-table schema."""
    return pa.Table.from_pylist([e.model_dump() for e in events], schema=SCHEMAS[model])
