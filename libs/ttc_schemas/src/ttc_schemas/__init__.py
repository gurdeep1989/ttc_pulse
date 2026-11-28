"""TTC Pulse shared schemas: GTFS-Realtime parsing, event models, Arrow schemas."""

from .events import ActivePeriod, Alert, InvalidEvent, ParseResult, TripUpdate, VehiclePosition
from .arrow import SCHEMAS, to_arrow_table
from .parse import FeedDecodeError, parse_alerts, parse_trip_updates, parse_vehicle_positions

__all__ = [
    "ActivePeriod",
    "Alert",
    "FeedDecodeError",
    "InvalidEvent",
    "ParseResult",
    "SCHEMAS",
    "TripUpdate",
    "VehiclePosition",
    "parse_alerts",
    "parse_trip_updates",
    "parse_vehicle_positions",
    "to_arrow_table",
]
