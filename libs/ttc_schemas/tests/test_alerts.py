import re
from datetime import datetime, timezone

from conftest import SNAPSHOT_KEY, SNAPSHOT_TS
from feeds import add_alert, feed
from ttc_schemas import ActivePeriod, parse_alerts

FEED_TS = datetime(2026, 11, 26, 1, 29, 0, tzinfo=timezone.utc)
ALERT_ID = "DevAPI-A7A47D84-4C20-4E7B-A011-BE3F74D8425A"


def parse(raw: bytes, snapshot_key: str = SNAPSHOT_KEY):
    return parse_alerts(raw, snapshot_ts=SNAPSHOT_TS, snapshot_key=snapshot_key)


def test_real_alert_parsed_with_deduplicated_routes_and_stops(alerts_raw):
    # First entity in the sample: 13 informed entities with repeated route/stop pairs.
    event = next(e for e in parse(alerts_raw).events if e.alert_id == ALERT_ID)

    dumped = event.model_dump()
    assert re.fullmatch(rf"{ALERT_ID}:[0-9a-f]{{40}}", dumped.pop("event_id"))
    assert dumped == {
        "schema_version": 1,
        "alert_id": ALERT_ID,
        "cause": "UNKNOWN_CAUSE",
        "effect": "UNKNOWN_EFFECT",
        "header_text": "Have proof of payment ready for",
        "description_text": "Have proof of payment ready for inspection.",
        "active_periods": [],
        "informed_routes": ["7", "84", "104", "984", "108", "106", "107", "105"],
        "informed_stops": ["3718", "3748", "3975", "3754", "3755", "3756", "3751", "3753",
                           "3750", "3749"],
        "feed_ts": FEED_TS,
        "snapshot_ts": SNAPSHOT_TS,
        "snapshot_key": SNAPSHOT_KEY,
    }


def test_every_alert_in_real_feed_is_valid(alerts_raw):
    result = parse(alerts_raw)

    assert len(result.events) == 18
    assert result.invalid == []


def test_unchanged_alert_keeps_its_event_id_across_snapshots():
    msg = feed()
    add_alert(msg, "A1")
    later = feed()
    later.header.timestamp += 60
    add_alert(later, "A1")

    (first,) = parse(msg.SerializeToString(), snapshot_key="k1").events
    (second,) = parse(later.SerializeToString(), snapshot_key="k2").events

    assert first.event_id == second.event_id


def test_changed_alert_text_gets_a_new_event_id():
    msg = feed()
    add_alert(msg, "A1", description="Detour via Queen St.")
    changed = feed()
    add_alert(changed, "A1", description="Detour via Adelaide St.")

    (before,) = parse(msg.SerializeToString()).events
    (after,) = parse(changed.SerializeToString()).events

    assert before.event_id != after.event_id


def test_english_translation_is_preferred():
    msg = feed()
    add_alert(msg, "A1", header={"fr": "Détour 504 King", "en": "504 King detour"})

    (event,) = parse(msg.SerializeToString()).events

    assert event.header_text == "504 King detour"


def test_active_period_with_open_end():
    msg = feed()
    add_alert(msg, "A1", periods=[(1795656000, None)])

    (event,) = parse(msg.SerializeToString()).events

    assert event.active_periods == [
        ActivePeriod(start_ts=datetime(2026, 11, 26, 1, 20, tzinfo=timezone.utc), end_ts=None)
    ]
