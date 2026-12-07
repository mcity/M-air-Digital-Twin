"""test_position_age.py - an aircraft is aged and flown on from when its POSITION was true.

    py -3.10 tests/test_position_age.py          (from Tools; pytest runs it too)

OpenSky gives two times for an aircraft: time_position, when the position was last updated, and
last_contact, when anything at all was last heard. adsb.py used to keep only the second, and to
dead reckon from the moment it asked. A position can be fifteen seconds old when it arrives, so
an aircraft at 60 m/s was drawn about 900 m behind where it was.

  the age        is the position's, not the last message's
  on the map     the aircraft is carried forward from where it was fifteen seconds ago
  no position    a state with no position time falls back to the last contact, as before
  the source     how the position was got (ADS-B, multilateration) is kept
  not for ever   an aircraft is never carried further than the feed will remember it

Needs no landscape, no network and no simulator.
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from surveillance_checks import BOX, Checks, FlatTerrain                     # noqa: E402

import adsb                                                                  # noqa: E402
from surveillance.mock import geo                                            # noqa: E402


def state(now, position_age, contact_age=1.0, source=0):
    """An OpenSky state vector, as the list it arrives as."""
    row = {"icao24": "a1b2c3", "callsign": "TEST1   ", "origin_country": "United States",
           "time_position": None if position_age is None else int(now - position_age),
           "last_contact": int(now - contact_age), "longitude": -83.70, "latitude": 42.30,
           "baro_altitude": 900.0, "on_ground": False, "velocity": 60.0, "true_track": 90.0,
           "vertical_rate": 0.0, "sensors": None, "geo_altitude": 930.0, "squawk": "1200",
           "spi": False, "position_source": source, "category": 2}
    return [row[name] for name in adsb.FIELDS]


class OneOldPosition:
    """A stand-in for adsb.OpenSky: one aircraft whose position is fifteen seconds old."""
    def __init__(self, *args, **kwargs):
        self.credits_left, self.last_error, self.set = 3990, None, None

    def states(self, box):
        now = time.time()
        return [adsb.Aircraft.from_state(state(now, 15.0, source=2))], int(now)


def run():
    check = Checks()
    now = float(int(time.time()))
    craft = adsb.Aircraft.from_state(state(now, 15.0))
    check("the age is the position's", abs(craft.age_s(now) - 15.0) < 0.01,
          "%.1f s (last contact was 1 s ago)" % craft.age_s(now))
    older = adsb.Aircraft.from_state(state(now, None, contact_age=7.0))
    check("with no position time, the last contact", abs(older.age_s(now) - 7.0) < 0.01,
          "%.1f s" % older.age_s(now))
    check("a time of zero is a time", craft.age_s(0.0) == 0.0
          and adsb.FeedHealth(1.0, now=lambda: 0.0).assess()["state"] == "starting")

    real = adsb.OpenSky
    adsb.OpenSky = OneOldPosition
    try:
        feed = adsb.Feed(FlatTerrain(), box=BOX, offset=34.0)
        feed.interval = 0.2
        feed.start()
        deadline = time.time() + 5.0
        while not feed.updates and time.time() < deadline:
            time.sleep(0.02)
        rows = feed.now()
        feed.stop()
    finally:
        adsb.OpenSky = real
    row = rows[0] if rows else {}
    moved = geo.distance(-83.70, 42.30, row.get("lon", -83.70), row.get("lat", 42.30))
    check("on the map it has flown those fifteen seconds", 880.0 <= moved <= 1000.0
          and 14.5 <= row.get("projected_s", 0) <= 16.5,
          "%.0f m east of its report, %.1f s projected" % (moved, row.get("projected_s", 0)))
    check("the reported age travels with it", 14.5 <= row.get("reported_s_ago", 0) <= 16.5)
    check("how the position was got is kept", row.get("surveillance") == "mlat"
          and row.get("position_source") == 2 and row.get("source") == "opensky",
          "%s, %s" % (row.get("surveillance"), row.get("source")))

    feed = adsb.Feed(FlatTerrain(), box=BOX, offset=34.0, forget=30.0)
    stale = adsb.Aircraft.from_state(state(time.time(), 400.0))
    feed.aircraft = [stale]
    row = feed.now()[0]
    check("never carried further than it is remembered", row["projected_s"] == 30.0,
          "%.0f s for a position 400 s old" % row["projected_s"])
    return check.done()


def test_position_age():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
