"""test_fly_mission_conditions.py - a flight in a dispatcher scenario's wind, against a stand-in drone.

    py -3.10 tests/test_fly_mission_conditions.py          (from Tools; pytest runs it too)

fly_mission.py --conditions flies a mission with a dispatch scenario beside it. Checked here:

  the wind is set    the simulator is told the scenario's wind, in the LEVEL's frame (worked out
                     through the landscape), and told again when the scenario file changes
  and held back      once the drone is flying into it, the simulator's wind is reduced to what
                     its stand-in airframe can hold the planned speed against, while the
                     battery model goes on using all of it
  the battery        energy.jsonl appears in the flight folder, the battery only falls, a
                     headwind costs more than a tailwind over the same route, and the
                     simulator's own battery is set to the model's value
  waiting is free    nothing is metered before the drone departs
  the flight         the operation still goes Accepted, Activated, Ended
  the clock          --time-scale shortens the real time between steps and not the step

Uses the real landscape plan, like test_control_loop.py, and is skipped without it.
"""
import asyncio
import io
import json
import math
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
from dispatch import wind as wind_module                                    # noqa: E402
from dispatch.inflight import FlightConditions                              # noqa: E402
from dispatch.scenario import Scenario, SCENARIOS                           # noqa: E402
from flightplan import DEFAULT_PLAN, Mission, Terrain, Waypoint             # noqa: E402

# West along a line of latitude, then back: a westerly is a headwind out and a tailwind home.
OUT = [("A", -83.6950, 42.2995), ("B", -83.6990, 42.2995)]
BACK = [("B", -83.6990, 42.2995), ("A", -83.6950, 42.2995)]


def scenario_file(folder, mission_path, speed_ms=12.0, from_deg=270.0):
    data = dict(Scenario.load(os.path.join(SCENARIOS, "kidney_windy_day.json")).data)
    data["name"] = "test conditions"
    data["mission"] = mission_path
    data["wind"] = {"surface": {"speed_ms": speed_ms, "from_deg": from_deg, "ref_height_m": 10},
                    "shear_exponent": 0.0, "gust_factor": 1.0}
    data["road"] = dict(data["road"], route=os.path.join(TOOLS, "dispatch", "data",
                                                         "road_route_yip_umh.json"))
    data["traffic"] = data["nodes"] = None
    path = os.path.join(folder, "scenario.json")
    with io.open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def fly(folder, terrain, route, name, **more):
    mission = Mission(name=name, plan=terrain.path)
    for label, lon, lat in route:
        mission.waypoints.append(Waypoint(label, lon, lat, 60.0, speed=15.0))
    path = os.path.join(folder, name + ".json")
    mission.save(path)
    scenario = scenario_file(folder, path, **more)
    legs = mission.legs(terrain)
    first = legs[0]
    ground = terrain.ground_elevation(first[0].lon, first[0].lat)
    north, east, down = terrain.ned(first[0].lon, first[0].lat, ground)
    fake_airsim.FakeDrone.spawn = (north, east, down)
    fake_airsim.FakeDrone.wind = (0.0, 0.0)
    fake_airsim.FakeDrone.silent_at = None
    fake_airsim.FakeDrone.has_battery = True
    fake_airsim.FakeDrone.batteries_set = []
    fake_airsim.FakeWorld.winds = []
    args = types.SimpleNamespace(
        mission=path, address="fake", list_capabilities=False,
        out=os.path.join(folder, name), track=True, track_hz=4.0, yaw="forward",
        force=False, fps=0.0, frames=False, video=False, sensor_hz=0.0, all=False,
        record_all=False, log_all=False, record=[], log_sensor=[], lateral=None,
        vertical=None, contingency=None, nonconforming_timeout=None,
        traffic=None, conditions=scenario, time_scale=1.0)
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
    rows = [json.loads(l) for l in io.open(os.path.join(args.out, "energy.jsonl"),
                                           encoding="utf-8")]
    states = [json.loads(l)["to"] for l in io.open(os.path.join(args.out, "operation.jsonl"),
                                                   encoding="utf-8")]
    return rows, states, scenario, mission


def run():
    if not os.path.isfile(DEFAULT_PLAN):
        print("skipped: no landscape plan at %s" % DEFAULT_PLAN)
        return 0
    check = Checks()
    terrain = Terrain()
    folder = tempfile.mkdtemp(prefix="conditions_")
    try:
        rows, states, scenario, mission = fly(folder, terrain, OUT, "out")
        check("the flight itself is unchanged", states[:2] == ["Accepted", "Activated"]
              and states[-1] == "Ended", " > ".join(states))
        check("energy.jsonl is in the flight folder", len(rows) >= 10
              and all(r["synthetic"] for r in rows), "%d rows" % len(rows))
        check("the battery only falls",
              all(b["battery_pct"] <= a["battery_pct"] for a, b in zip(rows, rows[1:]))
              and rows[-1]["battery_pct"] < rows[0]["battery_pct"],
              "%.2f%% to %.2f%%" % (rows[0]["battery_pct"], rows[-1]["battery_pct"]))
        check("waiting on the ground is free", rows[0]["battery_pct"] > 99.5 and rows[0]["t"] < 2.0,
              "first row %s" % {k: rows[0][k] for k in ("t", "battery_pct")})
        cruise = [r for r in rows if r["ground_ms"] > 10.0]
        check("flying west into a westerly is a headwind",
              bool(cruise) and all(abs(r["headwind_ms"] - 12.0) < 1.0 for r in cruise)
              and all(r["airspeed_ms"] > r["ground_ms"] + 10.0 for r in cruise),
              cruise and {k: cruise[0][k] for k in ("ground_ms", "airspeed_ms", "headwind_ms")})

        winds = list(fake_airsim.FakeWorld.winds)
        here = OUT[0]
        expect = wind_module.to_frame(terrain, here[1], here[2], wind_module.Wind(12.0, 270.0))
        check("the simulator was told the wind, in the level's frame",
              bool(winds) and math.hypot(winds[0][0] - expect[0], winds[0][1] - expect[1]) < 0.3
              and winds[0][2] == 0.0 and abs(math.hypot(*winds[0][:2]) - 12.0) < 0.1,
              "told %s, expected %s" % (winds[:1], tuple(round(v, 2) for v in expect)))
        least = min(math.hypot(w[0], w[1]) for w in winds)
        check("then held to what the stand-in airframe can fly into", 1.0 <= least <= 2.5
              and all(abs(r["headwind_ms"] - 12.0) < 1.0 for r in cruise),
              "least %.1f m/s set; the model still met %.1f" % (least, cruise[0]["headwind_ms"]))
        sets = list(fake_airsim.FakeDrone.batteries_set)
        check("and the model's battery, as it fell",
              len(sets) >= 3 and sets == sorted(sets, reverse=True)
              and abs(sets[-1] - rows[-1]["battery_pct"]) < 1.5,
              "%d times, last %.1f%%" % (len(sets), sets[-1] if sets else -1))
        used_out = rows[0]["battery_pct"] - rows[-1]["battery_pct"]

        rows, states, _, _ = fly(folder, terrain, BACK, "back")
        used_back = rows[0]["battery_pct"] - rows[-1]["battery_pct"]
        check("the same wind from behind costs less", used_back < 0.75 * used_out,
              "%.2f points into it, %.2f with it" % (used_out, used_back))

        # A change to the file during a flight: the next apply() uses it.
        conditions = FlightConditions(scenario, terrain)
        world = fake_airsim.FakeWorld(None, None)
        fake_airsim.FakeDrone.batteries_set = []
        drone = types.SimpleNamespace(sensors={})
        fake_airsim.FakeWorld.winds = []
        conditions.apply(world, drone)
        data = json.load(io.open(scenario, encoding="utf-8"))
        data["wind"]["surface"]["speed_ms"] = 20.0
        with io.open(scenario, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.utime(scenario, (conditions.mtime + 5, conditions.mtime + 5))
        conditions.apply(world, drone)
        told = [round(math.hypot(w[0], w[1]), 1) for w in fake_airsim.FakeWorld.winds]
        check("a changed scenario file changes the wind in flight", told == [12.0, 20.0], told)
        conditions.start()
        conditions.apply(world, drone)
        check("a drone with no Battery sensor is not told its charge",
              fake_airsim.FakeDrone.batteries_set == [], fake_airsim.FakeDrone.batteries_set)

        # The clock: faster by a shorter real period, the step itself untouched.
        scripts = os.path.join(folder, "scripts")
        os.makedirs(os.path.join(scripts, "sim_config"))
        mission.scene = "scene_mcity_sensors.jsonc"
        _, name = fly_mission.stage_scene(mission, scripts, terrain, time_scale=2.0)
        import recording
        staged = recording.load_jsonc(os.path.join(scripts, "sim_config", name))["clock"]
        plain = recording.load_jsonc(os.path.join(fly_mission.SCENE_DIR, mission.scene))["clock"]
        check("--time-scale 2 halves the real time between steps",
              staged["step-ns"] == plain["step-ns"]
              and staged["real-time-update-rate"] * 2 == plain["real-time-update-rate"],
              "%s -> %s" % (plain, staged))
    finally:
        fake_airsim.FakeDrone.has_battery = False
        shutil.rmtree(folder, ignore_errors=True)
    return check.done()


def test_fly_mission_conditions():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
