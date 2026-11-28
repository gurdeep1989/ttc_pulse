"""Test helpers: build small GTFS-Realtime feeds for edge cases the real sample lacks."""

from google.transit import gtfs_realtime_pb2 as g

FEED_TS = 1795656540  # 2026-11-26T01:29:00Z


def feed() -> g.FeedMessage:
    msg = g.FeedMessage()
    msg.header.gtfs_realtime_version = "2.0"
    msg.header.incrementality = g.FeedHeader.FULL_DATASET
    msg.header.timestamp = FEED_TS
    return msg


def add_vehicle(msg: g.FeedMessage, entity_id: str, vehicle_id: str = "4001",
                *, timestamp: int | None = 1795656500, position: bool = True,
                occupancy: bool = True) -> None:
    e = msg.entity.add(id=entity_id)
    v = e.vehicle
    v.vehicle.id = vehicle_id
    if position:
        v.position.latitude = 43.65
        v.position.longitude = -79.38
    if timestamp is not None:
        v.timestamp = timestamp
    if occupancy:
        v.occupancy_status = g.VehiclePosition.FEW_SEATS_AVAILABLE


def add_trip_update(msg: g.FeedMessage, entity_id: str, *, trip_id: str | None = "T1",
                    route_id: str | None = "504", vehicle_id: str | None = None,
                    stops: list[dict]) -> None:
    """stops: dicts with stop_sequence, stop_id, arrival, departure, no_data (all optional)."""
    e = msg.entity.add(id=entity_id)
    tu = e.trip_update
    if trip_id is not None:
        tu.trip.trip_id = trip_id
    if route_id is not None:
        tu.trip.route_id = route_id
    tu.trip.schedule_relationship = g.TripDescriptor.SCHEDULED
    if vehicle_id is not None:
        tu.vehicle.id = vehicle_id
    for s in stops:
        stu = tu.stop_time_update.add()
        if "stop_sequence" in s:
            stu.stop_sequence = s["stop_sequence"]
        if "stop_id" in s:
            stu.stop_id = s["stop_id"]
        if "arrival" in s:
            stu.arrival.time = s["arrival"]
        if "departure" in s:
            stu.departure.time = s["departure"]
        stu.schedule_relationship = (
            g.TripUpdate.StopTimeUpdate.NO_DATA if s.get("no_data")
            else g.TripUpdate.StopTimeUpdate.SCHEDULED
        )


def add_alert(msg: g.FeedMessage, entity_id: str, *, header: dict[str, str] | None = None,
              description: str = "Detour via Queen St.", routes: list[str] = ("504",),
              periods: list[tuple[int | None, int | None]] = ()) -> None:
    """header: language -> text (default English only)."""
    a = msg.entity.add(id=entity_id).alert
    a.cause = g.Alert.CONSTRUCTION
    a.effect = g.Alert.DETOUR
    for lang, text in (header or {"en": "504 King detour"}).items():
        a.header_text.translation.add(text=text, language=lang)
    a.description_text.translation.add(text=description, language="en")
    for r in routes:
        a.informed_entity.add(route_id=r)
    for start, end in periods:
        p = a.active_period.add()
        if start is not None:
            p.start = start
        if end is not None:
            p.end = end
