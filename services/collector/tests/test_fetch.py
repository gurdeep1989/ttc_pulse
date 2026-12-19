from datetime import datetime, timezone

from ttc_collector.feeds import USER_AGENT, fetch
from ttc_collector.pbheader import feed_header_ts

T0 = datetime(2026, 12, 9, 14, 5, 0, tzinfo=timezone.utc)
URL = "https://bustime.ttc.ca/gtfsrt/vehicles"


class FakeGet:
    """Returns (or raises) one scripted response per call and records the calls."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, timeout):
        self.calls.append({"url": url, "headers": headers, "timeout": timeout})
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, Exception):
            raise r
        return r


def run(get):
    sleeps = []
    result = fetch("vehicles", URL, get=get, sleep=sleeps.append, now=lambda: T0)
    return result, sleeps


def test_header_ts_from_real_feeds(vehicles_bytes, trips_bytes):
    # Values read with the official protobuf library on 2026-11-28.
    assert feed_header_ts(vehicles_bytes) == 1795656540
    assert feed_header_ts(trips_bytes) == 1795656539


def test_header_ts_of_garbage_is_none():
    assert feed_header_ts(b"<html>503</html>") is None
    assert feed_header_ts(b"") is None
    assert feed_header_ts(b"\x0a\xff") is None  # header length runs past the end


def test_success_first_try(vehicles_bytes):
    result, sleeps = run(FakeGet((200, vehicles_bytes)))

    assert result.ok
    assert result.attempts == 1
    assert result.http_status == 200
    assert result.error is None
    assert result.body == vehicles_bytes
    assert result.fetched_at == T0
    assert sleeps == []


def test_retries_twice_with_backoff_then_succeeds(vehicles_bytes):
    result, sleeps = run(FakeGet(TimeoutError("slow"), TimeoutError("slow"), (200, vehicles_bytes)))

    assert result.ok
    assert result.attempts == 3
    assert sleeps == [1.0, 2.0]


def test_gives_up_after_two_retries():
    get = FakeGet((503, b"Service Unavailable"))
    result, sleeps = run(get)

    assert not result.ok
    assert result.attempts == 3
    assert len(get.calls) == 3
    assert result.http_status == 503
    assert result.body is None
    assert "503" in result.error
    assert sleeps == [1.0, 2.0]


def test_200_html_page_is_a_failed_fetch():
    result, _ = run(FakeGet((200, b"<html>maintenance</html>")))

    assert not result.ok
    assert result.attempts == 3
    assert result.body is None
    assert "feed header" in result.error


def test_sends_user_agent(vehicles_bytes):
    get = FakeGet((200, vehicles_bytes))
    run(get)

    assert get.calls[0]["headers"] == {"User-Agent": USER_AGENT}
    assert "github.com/gurdeep1989/ttc_pulse" in USER_AGENT
