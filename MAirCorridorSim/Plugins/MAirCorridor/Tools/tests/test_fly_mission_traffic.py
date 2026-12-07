"""test_fly_mission_traffic.py - a flight with generated traffic, against a stand-in drone.

    py -3.10 tests/test_fly_mission_traffic.py          (from Tools; pytest runs it too)

fly_mission.py --traffic flies a mission with a scenario beside it. Checked here:

  it is written   the level's snapshot and the flight folder's traffic.jsonl both appear, in
                  the /2 format, marked synthetic
  the sim's time  the traffic's clock is the simulator's, read off the drone's position reports,
                  and starts at zero when the flight does
  the encounter   the scripted intruder appears about a kilometre ahead of where the drone
                  really is, on the encounter's schedule
  the flight      the operation still goes Accepted, Activated, Ended: traffic changes nothing
                  about how the mission is flown

Uses the real landscape plan, like test_control_loop.py, and is skipped without it.
"""
import asyncio
import io
import json
import os
import shutil
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)
from surveillance_checks import Checks                                      # noqa: E402

import fake_airsim                                                          # noqa: E402
fake_airsim.install()

import fly_mission                                                          # noqa: E402
from flightplan import DEFAULT_PLAN, Mission, Terrain, Waypoint             # noqa: E402
from surveillance.mock import geo                                           # noqa: E402

ROUTE = [("A", -83.6990, 42.2995), ("B", -83.6975, 42.2995), ("C", -83.6975, 42.3005)]
SCENARIO = {"format": "maircorridor-scenario/1", "name": "test encounter", "seed": 4,
            "warmup_s": 0,
            "encounters": [{"id": "ahead", "start_s": 3, "type": "ga_transit",
                            "relative_bearing_deg": 0, "range_m": 1000, "above_m": 30.48,
                            "speed_ms": 50, "duration_s": 60}]}


def run():
    if not os.path.isfile(DEFAULT_PLAN):
        print("skipped: no landscape plan at %s" % DEFAULT_PLAN)
        return 0
    check = Checks()
    terrain = Terrain()
    folder = tempfile.mkdtemp(prefix="traffic_")
    try:
        mission = Mission(name="traffic", plan=terrain.path)
        for name, lon, lat in ROUTE:
            mission.waypoints.append(Waypoint(name, lon, lat, 40.0, speed=8.0))
        path = os.path.join(folder, "mission.json")
        mission.save(path)
        scenario = os.path.join(folder, "scenario.json")
        with io.open(scenario, "w", encoding="utf-8") as f:
            json.dump(SCENARIO, f)
        snapshot = os.path.join(folder, "level.json")

        legs = mission.legs(terrain)
        first = legs[0]
        ground = terrain.ground_elevation(first[0].lon, first[0].lat)
        north, east, down = terrain.ned(first[0].lon, first[0].lat, ground)
        fake_airsim.FakeDrone.spawn = (north, east, down)
        fake_airsim.FakeDrone.wind = (0.0, 0.0)
        fake_airsim.FakeDrone.silent_at = None
        args = types.SimpleNamespace(
            mission=path, address="fake", list_capabilities=False,
            out=os.path.join(folder, "flight"), track=True, track_hz=4.0, yaw="forward",
            force=False, fps=0.0, frames=False, video=False, sensor_hz=0.0, all=False,
            record_all=False, log_all=False, record=[], log_sensor=[], lateral=None,
            vertical=None, contingency=None, nonconforming_timeout=None,
            traffic=scenario, traffic_seed=None, traffic_snapshot=snapshot)
        intent = fly_mission.build_intent(mission, terrain, args)
        from airspace import OperationalIntent
        intent = OperationalIntent.from_mission(mission, terrain, intent.settings,
                                                spawn_ned=(north, east, down))
        hold = fly_mission.HOLD_BEFORE_LAND_S
        fly_mission.HOLD_BEFORE_LAND_S = 1.0
        try:
            asyncio.run(fly_mission.fly(mission, legs, args, folder, terrain, intent))
        finally:
            fly_mission.HOLD_BEFORE_LAND_S = hold

        out = args.out
        states = [json.loads(l)["to"] for l in io.open(os.path.join(out, "operation.jsonl"),
                                                       encoding="utf-8")]
        check("the flight itself is unchanged", states[:2] == ["Accepted", "Activated"]
              and states[-1] == "Ended", " > ".join(states))
        lines = [json.loads(l) for l in io.open(os.path.join(out, "traffic.jsonl"),
                                                encoding="utf-8")]
        header, updates = lines[0], lines[1:]
        check("traffic.jsonl is in the flight folder", header.get("seed") == 4
              and len(updates) >= 10 and all(u["format"] == "maircorridor-traffic/2"
                                             and u["synthetic"] for u in updates),
              "%d updates" % len(updates))
        times = [u["sim_time"] for u in updates]
        gaps = sorted({round(b - a, 1) for a, b in zip(times, times[1:])})
        track = [json.loads(l) for l in io.open(os.path.join(out, "track.jsonl"), encoding="utf-8")]
        flown = (track[-1]["sim_ns"] - track[0]["sim_ns"]) / 1e9
        check("it keeps the simulator's time, a second at a time", times[0] <= 1.0
              and gaps == [1.0] and abs(times[-1] - flown) <= 1.5 and updates[0]["clock"] == "sim",
              "%.1f to %.1f s of a %.1f s flight, gaps %s" % (times[0], times[-1], flown, gaps))

        seen = [(u["sim_time"], a) for u in updates for a in u["aircraft"]
                if a.get("encounter_id") == "ahead"]
        check("the intruder appears on schedule", bool(seen) and 3.0 <= seen[0][0] <= 4.5,
              seen and "first seen at %.1f s" % seen[0][0])
        if seen:
            when, intruder = seen[0]
            own = min(track, key=lambda r: abs((r["sim_ns"] - track[0]["sim_ns"]) / 1e9 - when))
            lon, lat = terrain.lonlat_from_ned(own["north"], own["east"])
            away = geo.distance(lon, lat, intruder["lon"], intruder["lat"])
            above = intruder["altitude_m"] - terrain.elevation_from_down(own["down"])
            check("about a kilometre from where the drone really was", 900.0 <= away <= 1100.0
                  and 20.0 <= above <= 45.0 and intruder["over_landscape"] is True,
                  "%.0f m away, %.0f m above" % (away, above))
        level = json.load(io.open(snapshot, encoding="utf-8"))
        check("the level's file was written, stamped in wall time",
              level["format"] == "maircorridor-traffic/2" and level["fetched"] > 1.6e9
              and level["synthetic"] is True and "clock_time" in level)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return check.done()


def test_fly_mission_traffic():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
