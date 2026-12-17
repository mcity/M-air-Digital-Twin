"""test_surveillance_encounter.py - a scripted intruder is where the scenario said, and closes.

    py -3.10 tests/test_surveillance_encounter.py          (from Tools; pytest runs it too)

  head-on        1 km dead ahead and 100 ft above when it appears, flying the opposite way,
                 and it then passes straight over the ownship at that height
  from the side  starting off the right wing, it flies the course that meets a moving ownship
  no ownship     an encounter with nothing to be placed against waits, and says it is waiting
  from a mission the ownship's planned position at a time is where the mission puts it
  from a pose    the simulator's north, east and down become the position an intruder is
                 placed against

Needs no landscape and no simulator.
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from surveillance_checks import BOX, SCENARIOS, Checks, FlatTerrain          # noqa: E402

from surveillance.mock import geo                                            # noqa: E402
from surveillance.mock.encounters import MissionTimeline, OwnshipFromPose    # noqa: E402
from surveillance.mock.generator import Generator                            # noqa: E402
from surveillance.sources.mock import load_scenario                          # noqa: E402

FT = 0.3048
OWN = {"lon": -83.70, "lat": 42.30, "alt": 330.0, "track": 90.0, "speed": 15.0}


def fly(encounter, seconds=40.0, own=OWN):
    """The ownship flies straight; returns the intruder's start and the closest it came."""
    scenario = {"format": "maircorridor-scenario/1", "seed": 1,
                "encounters": [dict(encounter, start_s=5.0)]}
    gen = Generator(scenario, box=BOX)
    first, closest, t = None, (1e9, 0.0, 0.0), 0.0
    while t < seconds:
        t += 0.5
        lon, lat = geo.move(own["lon"], own["lat"], own["track"], own["speed"] * t)
        gen.set_ownship(lon, lat, own["alt"], own["track"], own["speed"])
        gen.advance(t)
        for row in gen.states():
            away = geo.distance(lon, lat, row["lon"], row["lat"])
            if first is None:
                first = dict(row, away=away, bearing=geo.bearing(lon, lat, row["lon"], row["lat"]),
                             above=row["alt"] - own["alt"])
            if away < closest[0]:
                closest = (away, row["alt"] - own["alt"], t)
    return first, closest, gen


def run():
    check = Checks()

    entry = load_scenario(os.path.join(SCENARIOS, "head_on_encounter.json"))["encounters"][0]
    first, closest, _ = fly(entry)
    check("head-on: 1 km dead ahead when it appears", first is not None
          and abs(first["away"] - 1000.0) < 1.0 and abs(geo.turn(90.0, first["bearing"])) < 0.1,
          first and "%.1f m on %.1f" % (first["away"], first["bearing"]))
    check("head-on: 100 ft above", abs(first["above"] - 100 * FT) < 0.01, "%.2f m" % first["above"])
    check("head-on: flying the opposite way", abs(geo.turn(270.0, first["track"])) < 0.1
          and first["encounter_id"] == "head-on-1", "%.1f" % first["track"])
    # Closing at 50 + 15 m/s from 1000 m: over the ownship about 15.4 s after it appears.
    check("head-on: passes straight over, still 100 ft above", closest[0] < 20.0
          and abs(closest[1] - 100 * FT) < 0.01 and abs(closest[2] - 5.0 - 1000.0 / 65.0) < 1.0,
          "%.1f m across at t = %.1f s" % (closest[0], closest[2]))

    side = {"id": "right", "type": "ga_transit", "relative_bearing_deg": 90, "range_m": 1500,
            "above_m": 0, "speed_ms": 45, "aim": "intercept"}
    first, closest, _ = fly(side, seconds=60.0)
    check("from the side: starts off the right wing", abs(geo.turn(180.0, first["bearing"])) < 0.1
          and abs(first["away"] - 1500.0) < 1.0, "%.0f m on %.0f" % (first["away"], first["bearing"]))
    check("from the side: meets a moving ownship", closest[0] < 25.0,
          "%.1f m at t = %.1f s" % (closest[0], closest[2]))

    fixed = dict(side, aim=200.0)
    first, _, _ = fly(fixed)
    check("a track given in degrees is flown", abs(geo.turn(200.0, first["track"])) < 0.1)

    gen = Generator({"encounters": [dict(side, start_s=2.0)]}, box=BOX)
    gen.advance(10.0)
    check("with no ownship it waits, and says so", gen.states() == []
          and gen.waiting == ["right"], gen.waiting)

    # The ownship from a mission: two waypoints 600 m apart at 10 m/s, a 5 s hold at the first.
    terrain = FlatTerrain()

    def waypoint(name, lon, lat, hold):
        return types.SimpleNamespace(name=name, lon=lon, lat=lat, speed=10.0, hold_s=hold,
                                     elevation=lambda _terrain: 330.0)
    lon_b, lat_b = geo.move(-83.70, 42.30, 90.0, 600.0)
    mission = types.SimpleNamespace(waypoints=[waypoint("A", -83.70, 42.30, 5.0),
                                               waypoint("B", lon_b, lat_b, 0.0)])
    line = MissionTimeline(mission, terrain)
    lon, lat, height, track, speed = line(35.0)          # 30 s into a 60 s leg
    check("from a mission: where the plan puts it", abs(line.duration - 65.0) < 1e-6
          and abs(geo.distance(-83.70, 42.30, lon, lat) - 300.0) < 0.5 and height == 330.0
          and abs(geo.turn(90.0, track)) < 0.1 and abs(speed - 10.0) < 1e-6,
          "%.1f m along, %.1f m/s on %.1f" % (geo.distance(-83.70, 42.30, lon, lat), speed, track))
    check("from a mission: holding, then finished", line(2.0)[4] == 0.0 and line(999.0)[4] == 0.0
          and abs(geo.distance(lon_b, lat_b, *line(999.0)[:2])) < 0.5)

    pose = OwnshipFromPose(terrain)
    north, east, down = terrain.ned(-83.70, 42.30, 330.0)
    for step in range(11):
        state = pose.report(north, east + 12.0 * step * 0.25, down, step * 0.25)
    check("from a pose: position, height, track and speed", abs(state[2] - 330.0) < 1e-6
          and abs(state[1] - 42.30) < 1e-6 and abs(geo.turn(90.0, state[3])) < 1.0
          and abs(state[4] - 12.0) < 0.5, "%.1f m/s on %.1f at %.1f m" % (state[4], state[3],
                                                                         state[2]))
    return check.done()


def test_surveillance_encounter():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
