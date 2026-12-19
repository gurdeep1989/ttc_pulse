"""Read the feed header timestamp from GTFS-Realtime bytes, with the standard library only.

A full protobuf parser would add megabytes to the Lambda package. The collector only
needs one number for its manifest: FeedMessage.header (field 1) -> FeedHeader.timestamp
(field 3, a varint). Anything malformed returns None, which the collector treats as
"not a GTFS-Realtime feed".
"""

_VARINT, _I64, _LEN, _I32 = 0, 1, 2, 5


class _Malformed(Exception):
    pass


def _varint(buf: bytes, pos: int) -> tuple[int, int]:
    value, shift = 0, 0
    while True:
        if pos >= len(buf) or shift > 63:
            raise _Malformed
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7


def _fields(buf: bytes):
    """Yield (field_number, wire_type, value) for each top-level field in buf."""
    pos = 0
    while pos < len(buf):
        key, pos = _varint(buf, pos)
        field, wire = key >> 3, key & 0x7
        if wire == _VARINT:
            value, pos = _varint(buf, pos)
        elif wire == _LEN:
            length, pos = _varint(buf, pos)
            if pos + length > len(buf):
                raise _Malformed
            value, pos = buf[pos : pos + length], pos + length
        elif wire in (_I64, _I32):
            size = 8 if wire == _I64 else 4
            if pos + size > len(buf):
                raise _Malformed
            value, pos = None, pos + size
        else:  # groups (3, 4) and unknown wire types never appear in GTFS-RT
            raise _Malformed
        yield field, wire, value


def feed_header_ts(raw: bytes) -> int | None:
    try:
        for field, wire, header in _fields(raw):
            if field == 1 and wire == _LEN:
                for h_field, h_wire, value in _fields(header):
                    if h_field == 3 and h_wire == _VARINT:
                        return value
                return None
    except _Malformed:
        return None
    return None
