"""Typed event models (spec §5.1, schema_version = 1). All timestamps are UTC."""

from dataclasses import dataclass
from typing import Generic, Literal, TypeVar

from pydantic import AwareDatetime, BaseModel, ConfigDict


class _Event(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1


class VehiclePosition(_Event):
    event_id: str  # "{vehicle_id}:{vehicle_ts_epoch}" — dedupe key
    vehicle_id: str
    trip_id: str | None  # None when out of service
    route_id: str | None
    latitude: float
    longitude: float
    bearing: float | None
    speed: float | None
    current_stop_sequence: int | None
    current_status: str | None  # INCOMING_AT, STOPPED_AT, IN_TRANSIT_TO
    stop_id: str | None
    occupancy_status: str | None
    vehicle_ts: AwareDatetime
    feed_ts: AwareDatetime
    snapshot_ts: AwareDatetime
    snapshot_key: str


class TripUpdate(_Event):
    """One stop prediction from a trip update."""

    event_id: str  # "{trip_id}:{stop_sequence}:{feed_ts_epoch}" — dedupe key
    trip_id: str
    route_id: str
    vehicle_id: str | None
    stop_sequence: int
    stop_id: str
    predicted_arrival_ts: AwareDatetime | None
    predicted_departure_ts: AwareDatetime | None
    schedule_relationship: str  # stop level: SCHEDULED, SKIPPED, NO_DATA
    trip_schedule_relationship: str  # trip level: SCHEDULED, NEW (added trip), CANCELED, …
    feed_ts: AwareDatetime
    snapshot_ts: AwareDatetime
    snapshot_key: str


class ActivePeriod(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    start_ts: AwareDatetime | None  # None = open start
    end_ts: AwareDatetime | None  # None = until further notice


class Alert(_Event):
    event_id: str  # "{alert_id}:{sha1(content)}" — unchanged alerts dedupe across snapshots
    alert_id: str
    cause: str
    effect: str
    header_text: str | None
    description_text: str | None
    active_periods: list[ActivePeriod]
    informed_routes: list[str]
    informed_stops: list[str]
    feed_ts: AwareDatetime
    snapshot_ts: AwareDatetime
    snapshot_key: str


E = TypeVar("E", bound=_Event)


@dataclass(frozen=True)
class InvalidEvent:
    """An entity that failed validation. Publishers send these to ttc.dlq.v1."""

    source: str  # "vehicle_positions" | "trip_updates" | "alerts"
    entity_id: str
    error: str
    snapshot_key: str


@dataclass(frozen=True)
class ParseResult(Generic[E]):
    events: list[E]
    invalid: list[InvalidEvent]
