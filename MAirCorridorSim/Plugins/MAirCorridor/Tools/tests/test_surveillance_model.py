"""test_surveillance_model.py - the /2 track format still reads as /1 to whatever read /1.

    py -3.10 tests/test_surveillance_model.py          (from Tools; pytest runs it too)

The level's reader was written for "maircorridor-traffic/1" and has not changed. It keys every
aircraft on "icao24", reads "on_ground" and "over_landscape" as true or false and nothing else,
and ignores what it does not know. So /2 may ADD and may do nothing else, and this checks that:
every key /1 wrote is still written, with the same type, for an OpenSky aircraft, a generated
one and a Remote ID drone; every aircraft has an "icao24" of its own; and the new fields say
what they should.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from surveillance_checks import BOX, SCENARIOS, Checks, FlatTerrain          # noqa: E402

import adsb                                                                  # noqa: E402
from surveillance.clock import ManualClock                                   # noqa: E402
from surveillance.model import Track, tracks_from_payload                    # noqa: E402
from surveillance.sources.mock import MockSource                             # noqa: E402

TOP_V1 = {"format": str, "source": str, "fetched": float, "box": list, "altitude_datum": dict,
          "vertical_datum": str, "frame": dict, "aircraft": list}
TOP_V1_MAY_BE_NONE = ("server_time", "credits_left", "health")
AIRCRAFT_V1 = {"icao24": str, "lon": float, "lat": float, "altitude_m": float, "on_ground": bool,
               "age_s": float, "altitude_from": str, "class": str, "class_source": str,
               "span_m": float, "north": float, "east": float, "down": float, "unreal_cm": list,
               "over_landscape": bool, "unreal_yaw_deg": float, "unreal_velocity_cm_s": list}
AIRCRAFT_V1_MAY_BE_NONE = ("callsign", "country", "baro_m", "geo_m", "speed_ms", "track_deg",
                           "climb_ms", "squawk", "category", "ground_m", "agl_m")
AIRCRAFT_V2 = ("source", "surveillance", "key", "ids", "quality", "synthetic", "sim_time",
               "encounter_id", "operator_position", "position_source")


def wrong(row, typed, optional):
    out = []
    for key, kind in typed.items():
        if key not in row:
            out.append("%s is missing" % key)
        elif not isinstance(row[key], kind) or (kind is float and isinstance(row[key], bool)):
            out.append("%s is %r" % (key, row[key]))
    out += ["%s is missing" % key for key in optional if key not in row]
    return out


def run():
    check = Checks()
    terrain, datum = FlatTerrain(), adsb.Datum(offset=34.0)

    # An OpenSky aircraft, the way the wrapper hands it on.
    now = 1000.0
    real = Track.from_aircraft(
        adsb.Aircraft(icao24="a1b2c3", callsign="DAL123", lon=-83.70, lat=42.30, geo_m=900.0,
                      baro_m=880.0, on_ground=False, speed_ms=120.0, track_deg=90.0,
                      climb_ms=0.0, last_contact=now, seen_at=now, time_position=now - 4.0,
                      category=4, position_source=2),
        source="opensky", surveillance="mlat", ids={"icao24": "a1b2c3", "callsign": "DAL123"})
    payload = adsb.payload_for([real], terrain, datum, BOX, 999, 3990, None, now=now)
    row = payload["aircraft"][0]
    check("format is /2", payload["format"] == "maircorridor-traffic/2", payload["format"])
    problems = wrong(payload, TOP_V1, TOP_V1_MAY_BE_NONE)
    check("every top-level /1 key is still there", not problems, "; ".join(problems))
    problems = wrong(row, AIRCRAFT_V1, AIRCRAFT_V1_MAY_BE_NONE)
    check("every per-aircraft /1 key is still there", not problems, "; ".join(problems))
    missing = [k for k in AIRCRAFT_V2 if k not in row]
    check("the /2 fields are there", not missing, ", ".join(missing))
    check("a real aircraft is not synthetic", row["synthetic"] is False
          and payload["synthetic"] is False, "%s %s" % (row["synthetic"], payload["synthetic"]))
    check("how the position was got is carried", row["surveillance"] == "mlat"
          and row["key"] == "adsb:a1b2c3", "%s %s" % (row["surveillance"], row["key"]))
    check("age is the position's age", abs(row["age_s"] - 4.0) < 0.05, row["age_s"])

    # Generated traffic, ADS-B and Remote ID together.
    source = MockSource.from_file(os.path.join(SCENARIOS, "corridor_background.json"),
                                  box=BOX, datum=datum, clock=ManualClock())
    picture = adsb.Picture(source, terrain, datum, BOX)
    rows = {}
    for _ in range(600):
        for one in picture.update()["aircraft"]:
            rows[one["icao24"]] = one
        source.clock.advance(1.0)
    payload = picture.payload
    kinds = sorted({r["surveillance"] for r in rows.values()})
    check("ADS-B and Remote ID tracks were both generated", kinds == ["adsb", "rid-standard"],
          "%d tracks: %s" % (len(rows), kinds))
    problems = []
    for one in rows.values():
        problems += wrong(one, AIRCRAFT_V1, AIRCRAFT_V1_MAY_BE_NONE)
        problems += ["%s is missing" % k for k in AIRCRAFT_V2 if k not in one]
    check("generated tracks keep every /1 key and type", not problems,
          "; ".join(sorted(set(problems))))
    check("every generated track says synthetic and mock",
          all(r["synthetic"] is True and r["source"] == "mock" for r in rows.values())
          and payload["synthetic"] is True and payload["clock"] == "sim")
    now_rows = payload["aircraft"]
    names = [r["icao24"] for r in now_rows]
    check("every aircraft has an icao24 of its own",
          all(names) and len(set(names)) == len(names), "%d aircraft" % len(names))
    check("no generated identifier could be a real one",
          all(n.startswith("~") or n.startswith("rid:SIM") for n in rows),
          sorted(rows)[:3])
    drones = [r for r in rows.values() if r["surveillance"] == "rid-standard"]
    check("a Remote ID track has its operator, in the frame too",
          bool(drones) and all(r["operator_position"] and "unreal_cm" in r["operator_position"]
                               and r["ids"]["uas_id"] and r["class"] == "uav" for r in drones),
          "%d drones" % len(drones))
    level = adsb.for_the_level(payload)
    check("the level's copy is stamped in wall time", level["fetched"] > 1.6e9
          and level["clock_time"] == payload["fetched"] and payload["fetched"] < 1e6,
          "%.0f" % level["fetched"])

    # A /1 recording still loads.
    old = {"format": "maircorridor-traffic/1", "source": "OpenSky Network", "fetched": 5.0,
           "aircraft": [{"icao24": "c0ffee", "callsign": "N123AB", "lon": -83.7, "lat": 42.3,
                         "geo_m": 700.0, "baro_m": None, "on_ground": False, "speed_ms": 50.0,
                         "track_deg": 10.0, "climb_ms": 0.0, "age_s": 3.0, "category": 2}]}
    back = tracks_from_payload(old, 100.0)
    check("a /1 recording still loads", len(back) == 1 and back[0].source == "opensky"
          and back[0].synthetic is False and abs(back[0].age_s(100.0) - 3.0) < 1e-6,
          "%s" % [(t.icao24, t.source) for t in back])
    return check.done()


def test_surveillance_model():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
