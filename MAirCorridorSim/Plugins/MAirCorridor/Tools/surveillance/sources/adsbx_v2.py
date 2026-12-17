"""adsbx_v2.py - the one parser for the format most ADS-B data arrives in.

    Used by sources/adsbx_api.py now and by the receiver source later; not run on its own.

WHAT THIS IS FOR. There is no single ADS-B provider everyone uses, but there is a format: the
"ADS-B Exchange v2" JSON, which is readsb's aircraft.json with the same field names. airplanes.live,
adsb.fi, ADS-B Exchange and others serve it from an API, and a readsb or dump1090-fa receiver
writes it to a file. So one parser covers the API and most of a local receiver, and that is this.

WHAT IS READ, and what becomes of it (a field that is missing is simply not known):

    hex                 the address. A leading "~" marks one that is not a real ICAO address
                        (TIS-B and the like) and is kept, so it can never collide with a real one
    flight, r, t        callsign, registration and type code
    lat, lon            the position. An aircraft without one is passed over
    seen_pos            SECONDS SINCE THAT POSITION WAS TRUE. This is the age of the position
                        itself, which OpenSky makes you work out; it becomes time_position
    alt_geom            feet above the WGS84 ELLIPSOID. Becomes geo_m and is converted by the
                        geoid, at that aircraft's position, like every other geometric altitude
    alt_baro            feet of pressure altitude, or the word "ground". Becomes baro_m, is never
                        geoid corrected, and is used only when there is no geometric altitude
    gs, track           knots over the ground and degrees true
    baro_rate, geom_rate   feet a minute
    category            "A1" to "C3", the ADS-B emitter category, which picks the model
    type                how it was seen: adsb_icao, mlat, tisb_icao, adsr_icao, mode_s, ...
    nic, nac_p, rc, sil how good the position claims to be; carried in `quality`
    squawk, emergency

The top of the message is {"now": ..., "ac": [...]} from an API (now in milliseconds) or
{"now": ..., "aircraft": [...]} from a receiver (now in seconds). Both are taken.

WHAT IT NEVER DOES. It does not fetch anything, and it does not trust what it is given: a
malformed aircraft is counted and passed over rather than allowed to stop the feed, and a
message that is not this format at all raises ValueError so the source can report a failure
instead of an empty sky.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from surveillance.model import Track                                                # noqa: E402

FT = 0.3048
KT = 0.514444
FPM = 0.3048 / 60.0

# "A1" is emitter category set A, number 1. OpenSky numbers the same list straight through, and
# those numbers are what adsb.CATEGORY_CLASS is keyed on. A0, B0, C0 and D0 mean "no information".
CATEGORY_NUMBER = {"A1": 2, "A2": 3, "A3": 4, "A4": 5, "A5": 6, "A6": 7, "A7": 8,
                   "B1": 9, "B2": 10, "B3": 11, "B4": 12, "B6": 14, "B7": 15,
                   "C1": 16, "C2": 17, "C3": 18, "C4": 19, "C5": 20}


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def surveillance_of(kind):
    """readsb's `type` field, as the word a track carries."""
    kind = (kind or "").lower()
    for prefix, word in (("adsb", "adsb"), ("adsr", "adsr"), ("tisb", "tisb"), ("mlat", "mlat"),
                         ("adsc", "adsc"), ("mode_s", "mode-s")):
        if kind.startswith(prefix):
            return word
    return "other" if kind else None


def aircraft_list(message):
    """(the list of aircraft, the message's own time in seconds or None). Raises ValueError
    when this is not an ADSBx v2 or aircraft.json message."""
    if not isinstance(message, dict):
        raise ValueError("the answer was not a JSON object")
    for key in ("ac", "aircraft"):
        if isinstance(message.get(key), list):
            stamp = _number(message.get("now"))
            if stamp is not None and stamp > 1e11:
                stamp /= 1000.0                    # an API gives milliseconds
            return message[key], stamp
    raise ValueError("the answer has no \"ac\" or \"aircraft\" list, so it is not ADSBx v2: %s"
                     % (str(message.get("msg") or sorted(message))[:120]))


def parse(message, now, source, synthetic=False):
    """(tracks, how many aircraft were passed over) from one ADSBx v2 message.

    `now` is the time it was received, on the caller's clock, and each position is dated back
    from it by its own seen_pos. `source` is written into each track: the provider's name for
    an API, as the roadmap asks, so whoever shows the traffic can say whose it is."""
    rows, _stamp = aircraft_list(message)
    tracks, skipped = [], 0
    for row in rows:
        try:
            track = _track(row, now, source, synthetic)
        except (TypeError, ValueError, AttributeError):
            track = None
        if track is None:
            skipped += 1
        else:
            tracks.append(track)
    return tracks, skipped


def _track(row, now, source, synthetic):
    lat, lon = _number(row.get("lat")), _number(row.get("lon"))
    address = str(row.get("hex") or "").strip().lower()
    if lat is None or lon is None or not address:
        return None
    if not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
        return None
    baro = row.get("alt_baro")
    on_ground = isinstance(baro, str) and baro.strip().lower() == "ground"
    baro_ft, geom_ft = _number(baro), _number(row.get("alt_geom"))
    seen_pos = _number(row.get("seen_pos"))
    if seen_pos is None:
        seen_pos = _number(row.get("seen")) or 0.0
    seen = _number(row.get("seen"))
    speed, track = _number(row.get("gs")), _number(row.get("track"))
    rate = _number(row.get("baro_rate"))
    if rate is None:
        rate = _number(row.get("geom_rate"))
    callsign = str(row.get("flight") or "").strip() or None
    how = surveillance_of(row.get("type"))
    squawk = row.get("squawk")
    return Track(
        icao24=address, callsign=callsign, country=None, lon=lon, lat=lat,
        baro_m=None if baro_ft is None else round(baro_ft * FT, 1),
        geo_m=None if geom_ft is None else round(geom_ft * FT, 1),
        on_ground=on_ground,
        speed_ms=None if speed is None else round(speed * KT, 2),
        track_deg=None if track is None else track % 360.0,
        climb_ms=None if rate is None else round(rate * FPM, 2),
        last_contact=now - (seen if seen is not None else seen_pos),
        squawk=None if squawk is None else str(squawk), seen_at=now,
        category=CATEGORY_NUMBER.get(str(row.get("category") or "").upper()),
        time_position=now - max(0.0, seen_pos), position_source=None,
        source=source, surveillance=how or "adsb", synthetic=synthetic,
        ids={"icao24": None if address.startswith("~") else address, "address": address,
             "callsign": callsign, "registration": row.get("r"), "type_code": row.get("t")},
        quality={"type": row.get("type"), "nic": row.get("nic"), "nac_p": row.get("nac_p"),
                 "rc": row.get("rc"), "sil": row.get("sil"),
                 "emergency": row.get("emergency"),
                 "non_icao_address": address.startswith("~")})
