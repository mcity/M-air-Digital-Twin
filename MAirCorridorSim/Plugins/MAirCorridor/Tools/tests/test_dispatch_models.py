"""Proves the dispatcher demo's models give the story they are for, and for the right reasons.

    python tests/test_dispatch_models.py

No simulator, no network and no landscape plan: a flat stand-in landscape is enough, because the
models work in longitude and latitude and ask the landscape only for the ground's height.

WHAT IS PROVED:
  * the wind strengthens with height, and its head and cross components are right;
  * a wind is turned into the level's frame through the landscape, not by an assumed angle;
  * the windy-day scenario gives the drone about 15 minutes and about 15% battery, the
    ambulance about 17 minutes, and the verdict is the ambulance;
  * the calm-day scenario lets the drone pass the 50% reserve, and the verdict is the drone;
  * the same scenario gives the same answer twice;
  * a headwind beyond the airframe's airspeed slows it, and one it cannot beat stops the trip;
  * congestion slows the ambulance, and the route is the one shipped.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from surveillance_checks import Checks, FlatTerrain, TOOLS           # noqa: E402

from dispatch import compare, energy, roads, wind                    # noqa: E402
from dispatch.scenario import Scenario, SCENARIOS                    # noqa: E402


def run():
    check = Checks()
    terrain = FlatTerrain()
    windy = Scenario.load(os.path.join(SCENARIOS, "kidney_windy_day.json"))
    calm = Scenario.load(os.path.join(SCENARIOS, "kidney_calm_day.json"))

    # ---- wind --------------------------------------------------------------------------------
    source = windy.wind()
    low, high = source.at(-83.6, 42.25, 10.0), source.at(-83.6, 42.25, 100.0)
    check("wind strengthens with height", high.speed_ms > low.speed_ms * 1.4,
          "%.1f at 10 m, %.1f at 100 m" % (low.speed_ms, high.speed_ms))
    w = wind.Wind(10.0, 270.0)
    head, cross = w.components(270.0)
    check("a wind from dead ahead is all headwind", abs(head - 10.0) < 1e-6 and abs(cross) < 1e-6)
    head, cross = w.components(90.0)
    check("and from behind is a tailwind", abs(head + 10.0) < 1e-6)
    head, cross = w.components(0.0)
    check("a wind from the left is a crosswind", abs(head) < 1e-6 and abs(cross + 10.0) < 1e-6,
          "head %.2f cross %.2f" % (head, cross))
    north, east = wind.to_frame(terrain, -83.6, 42.25, wind.Wind(10.0, 270.0))
    check("a westerly blows east in a north-up frame", abs(north) < 0.2 and abs(east - 10.0) < 0.2,
          "north %.2f east %.2f" % (north, east))

    class Turned(FlatTerrain):
        """A landscape whose 'north' is true east, as a level's axes may be."""
        def ned(self, lon, lat, elevation_m):
            n, e, d = FlatTerrain.ned(self, lon, lat, elevation_m)
            return e, -n, d
    north, east = wind.to_frame(Turned(), -83.6, 42.25, wind.Wind(10.0, 270.0))
    check("the frame comes from the landscape, not assumed", abs(north - 10.0) < 0.2 and abs(east) < 0.2,
          "north %.2f east %.2f" % (north, east))
    shifted = wind.MockJoulesSource({"surface": {"speed_ms": 5, "from_deg": 270},
                                     "shear_exponent": 0.0,
                                     "shifts": [{"at_s": 100, "over_s": 50, "from_deg": 180,
                                                 "speed_scale": 2.0}]})
    before, after = shifted.at(0, 0, 10, 50.0), shifted.at(0, 0, 10, 200.0)
    check("a shift changes the wind after its time",
          abs(before.from_deg - 270) < 1e-6 and abs(after.from_deg - 180) < 1e-6
          and abs(after.speed_ms - 10.0) < 1e-6, "%s -> %s" % (before.as_dict(), after.as_dict()))

    # ---- energy ------------------------------------------------------------------------------
    profile = energy.profile_from(windy.data["drone"])
    check("power rises steeply with airspeed",
          energy.power_w(profile, 32.0) > 1.8 * energy.power_w(profile, 19.5),
          "%.0f W at 19.5, %.0f W at 32" % (energy.power_w(profile, 19.5),
                                            energy.power_w(profile, 32.0)))
    speed, air = energy.ground_speed(profile, 19.5, 20.0, 0.0)
    check("a headwind past its airspeed slows it", speed < 19.5 and abs(air - 34.0) < 1e-6,
          "ground %.1f air %.1f" % (speed, air))

    # ---- the story ---------------------------------------------------------------------------
    result = compare.run(windy, terrain)
    drone, ambulance, verdict = result["drone"], result["ambulance"], result["verdict"]
    check("windy: the drone takes about 15 minutes", 14 * 60 <= drone["duration_s"] <= 16 * 60,
          compare.minutes(drone["duration_s"]))
    check("windy: it lands with about 15% battery", 12.0 <= drone["battery_end_pct"] <= 18.0,
          "%.1f%%" % drone["battery_end_pct"])
    check("windy: the ambulance takes about 17 minutes",
          16 * 60 <= ambulance["duration_s"] <= 18 * 60, compare.minutes(ambulance["duration_s"]))
    check("windy: the verdict is the ambulance",
          verdict["vehicle"] == "ambulance" and not verdict["drone_allowed"], verdict["reason"])
    check("windy: the drone was the quicker one", verdict["time_difference_s"] > 60.0,
          "%.0f s" % verdict["time_difference_s"])
    check("the result says it is synthetic",
          result["synthetic"] and drone["wind"]["synthetic"]
          and ambulance["road_traffic"]["synthetic"])
    again = compare.run(Scenario.load(windy.path), terrain)
    check("the same scenario gives the same answer",
          again["drone"]["battery_end_pct"] == drone["battery_end_pct"]
          and again["ambulance"]["duration_s"] == ambulance["duration_s"]
          and again["drone"]["timeline"] == drone["timeline"])
    rows = drone["timeline"]
    check("the battery only goes down",
          all(b["battery_pct"] <= a["battery_pct"] for a, b in zip(rows, rows[1:])),
          "%d rows" % len(rows))

    result = compare.run(calm, terrain)
    check("calm: the drone keeps its reserve", result["drone"]["battery_end_pct"] >= 50.0,
          "%.1f%%" % result["drone"]["battery_end_pct"])
    check("calm: the verdict is the drone", result["verdict"]["vehicle"] == "drone",
          result["verdict"]["reason"])

    gale = windy.copy()
    gale.data["wind"]["surface"]["speed_ms"] = 30.0
    result = compare.run(gale, terrain)
    check("a wind it cannot beat stops the trip",
          not result["drone"]["arrived"] and result["verdict"]["vehicle"] == "ambulance",
          result["verdict"]["reason"])

    # ---- roads -------------------------------------------------------------------------------
    clear = roads.RoadRoute.load(windy.resolve(windy.data["road"]["route"]))
    busy = windy.road()
    check("the shipped road route is about 21 km", 19000 < clear.length_m < 23000,
          "%.1f km" % (clear.length_m / 1000.0))
    check("congestion slows the ambulance",
          roads.simulate_ground_trip(busy, windy.data["ambulance"])["duration_s"]
          > roads.simulate_ground_trip(clear, windy.data["ambulance"])["duration_s"] + 20.0)
    check("the route is drawn in congestion levels",
          {"clear", "heavy"} <= {run["level"] for run in busy.coloured()},
          sorted({run["level"] for run in busy.coloured()}))
    check("lights and siren beat ordinary traffic",
          ambulance["driving_s"] < ambulance["ordinary_traffic_s"])
    return check.done()


def test_dispatch_models():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
