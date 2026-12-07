"""inflight.py - the day's conditions during a flight in the simulator: its wind, and its battery.

    Used by fly_mission.py --conditions; not run on its own.

WHAT THIS IS FOR. The dispatcher's fast model says what a trip will cost. Flying the same trip
in the simulator should show the same thing happening: the wind on the drone, and the battery
falling as fast as the model said. This takes each position the drone reports, works out how it
is moving, and runs the SAME energy meter the fast model uses (energy.EnergyMeter) on what the
drone actually did. Once a second it prints an ENERGY line for whoever is watching and writes it
to energy.jsonl in the flight folder.

TWO HALVES, BECAUSE OF WHO MAY TALK TO THE SIMULATOR. observe() is called from the thread that
receives positions and only does arithmetic. apply() is called from the flight's own loop and is
the only part that calls the simulator: it sets the simulator's wind to the wind where the drone
is, and sets the simulator's battery to the meter's value, so the level's weather and the
drone's own battery sensor agree with the dashboard.

THE SIMULATOR'S WIND IS ONE VECTOR FOR THE WHOLE WORLD. So it is set to the wind at the drone,
and set again as the drone moves and as time passes. That is right for the drone and wrong for
anything else in the scene, which is acceptable for one aircraft.

AND IT IS HELD TO WHAT THE SIMULATOR'S AIRFRAME CAN FLY INTO. The quadrotor in the scene stands
in for the delivery drone in the scenario, and it is slower: flown into the scenario's full 12 m/s
headwind it made 10.9 m/s over the ground against a planned 19.5 (measured, 3 December 2026),
which would have made the flight ten minutes longer than the trip it is meant to show. So the
wind set in the simulator is scaled down until the headwind leaves the stand-in able to hold the
planned ground speed (SIM_MAX_AIRSPEED_MS). THE BATTERY MODEL ALWAYS USES THE FULL WIND: only
the push on the stand-in airframe is reduced, and the flight says so when it does it.

THE SCENARIO FILE IS READ AGAIN WHEN IT CHANGES, so a wind challenge added from the dashboard
during a flight takes effect in the flight.

WHAT IT NEVER DOES. It does not fly the drone or change its route, and it does not stop a
flight: if the battery reaches zero it says so and the flight carries on, because showing what
would have happened is the point. A failure here is reported once and the flight continues
without conditions.
"""
import io
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dispatch import wind as wind_module                                            # noqa: E402
from dispatch.energy import EnergyMeter                                             # noqa: E402
from dispatch.scenario import Scenario                                              # noqa: E402
from surveillance.mock import geo                                                   # noqa: E402

STEP_S = 0.2                  # the meter is stepped no more often than this
# The most the simulator's stand-in quadrotor is asked to fly through the air: the speed the
# controller was measured to hold (flightplan.MAX_CONTROLLER_SPEED_MS). A scenario can say
# otherwise for a faster airframe: "simulator": {"max_airspeed_ms": 30}.
SIM_MAX_AIRSPEED_MS = 21.0
SAY_EVERY_S = 1.0


class FlightConditions:
    def __init__(self, scenario_path, terrain, out_dir=None):
        self.path = scenario_path
        self.terrain = terrain
        self.scenario = Scenario.load(scenario_path)
        self.mtime = os.path.getmtime(scenario_path)
        self.wind = self.scenario.wind()
        self.meter = EnergyMeter(self.scenario.data["drone"], self.wind)
        self.reserve = float(self.scenario.policy["min_reserve_pct"])
        self.log = io.open(os.path.join(out_dir, "energy.jsonl"), "w", encoding="utf-8",
                           newline="\n", buffering=1) if out_dir else None
        self.started = False
        self.t0 = None                # the simulator's time when metering began
        self.last = None              # (t, lon, lat, elevation) of the last metered position
        self.here = None              # (lon, lat, agl, t) now, for apply()
        self.next_say = 0.0
        self.failed = None
        self.empty_said = False
        self.wind_set = None
        self.battery_set = None
        self.wind_scale = 1.0         # how much of the wind the simulator's airframe is given
        self.scale_said = None
        self.began = time.monotonic()

    def describe(self):
        here = self.scenario.request["from"]
        w = self.wind.at(float(here["lon"]), float(here["lat"]), 100.0)
        return ("%s: wind %.0f m/s from %03.0f at 100 m (%s), battery from %s's figures"
                % (self.scenario.name, w.speed_ms, w.from_deg, self.wind.name,
                   self.meter.profile["name"]))

    def start(self):
        """Begin metering: called when the drone departs, so waiting on the ground is free."""
        self.started = True

    # ---- arithmetic only: called for every position report -----------------------------------
    def observe(self, north, east, down, sim_ns=None):
        if self.failed or not self.started:
            return None
        try:
            now = (time.monotonic() - self.began) if sim_ns is None else sim_ns / 1e9
            if self.t0 is None:
                self.t0 = now
            t = now - self.t0
            lon, lat = self.terrain.lonlat_from_ned(north, east)
            elevation = self.terrain.elevation_from_down(down)
            if self.last is None:
                self.last = (t, lon, lat, elevation)
                return None
            dt = t - self.last[0]
            if dt < STEP_S:
                return None
            ground = self.terrain.ground_elevation(lon, lat)
            agl = elevation - (ground if ground is not None else elevation)
            moved = geo.distance(self.last[1], self.last[2], lon, lat)
            track = geo.bearing(self.last[1], self.last[2], lon, lat) if moved > 0.05 else 0.0
            row = self.meter.step(dt, lon, lat, agl, track, moved / dt,
                                  (elevation - self.last[3]) / dt, t)
            self.last = (t, lon, lat, elevation)
            self.here = (lon, lat, agl, t)
            if t >= self.next_say:
                self.next_say = t + SAY_EVERY_S
                row = dict(row, min_reserve_pct=self.reserve, synthetic=True)
                if self.log:
                    self.log.write(json.dumps(row) + "\n")
                print("ENERGY " + json.dumps(row), flush=True)
            if row["battery_pct"] <= 0.0 and not self.empty_said:
                self.empty_said = True
                print("warning:  the modelled battery is empty %.0f s into the flight. A real "
                      "aircraft would be down; this one flies on to show the rest." % t, flush=True)
            return row
        except Exception as e:
            self._fail(e)
            return None

    # ---- the only part that calls the simulator: called from the flight's loop ---------------
    def apply(self, world, drone):
        if self.failed:
            return
        try:
            self._reload()
            here = self.here
            if here is None:
                place = self.scenario.request["from"]
                here = (float(place["lon"]), float(place["lat"]), 10.0, 0.0)
            wind = self.wind.at(*here)
            north, east = wind_module.to_frame(self.terrain, here[0], here[1], wind)
            scale = self._sim_wind_scale()
            north, east = north * scale, east * scale
            if self.wind_set is None or math.hypot(north - self.wind_set[0],
                                                   east - self.wind_set[1]) > 0.2:
                world.set_wind_velocity(north, east, 0.0)
                self.wind_set = (north, east)
            # Only a drone that has a battery sensor called Battery can be told its charge.
            if self.started and "Battery" in getattr(drone, "sensors", {}):
                pct = max(0.0, min(100.0, self.meter.pct))
                if self.battery_set is None or abs(pct - self.battery_set) >= 0.2:
                    drone.set_battery_remaining(pct)
                    self.battery_set = pct
        except Exception as e:
            self._fail(e)

    def _sim_wind_scale(self):
        """How much of the wind to set in the simulator, so its airframe can hold the planned
        ground speed into the headwind it is meeting. 1 when it can anyway."""
        top = float((self.scenario.data.get("simulator") or {}).get("max_airspeed_ms",
                                                                    SIM_MAX_AIRSPEED_MS))
        row = self.meter.last
        head = 0.0 if not row else float(row["headwind_ms"])
        spare = top - self.meter.profile["cruise_ms"]
        scale = 1.0 if head <= max(0.0, spare) else max(0.0, spare) / head
        # Moved gently, so a turn does not snap the wind from one value to another.
        self.wind_scale += max(-0.1, min(0.1, scale - self.wind_scale))
        limited = scale < 0.999
        if limited != bool(self.scale_said):
            self.scale_said = limited
            if limited:
                print("conditions the simulator's wind is held to about %d%% of the scenario's: "
                      "its airframe flies at most %.0f m/s through the air and the plan is "
                      "%.1f m/s over the ground into a %.0f m/s headwind. The battery model "
                      "uses the full wind."
                      % (round(scale * 100), top, self.meter.profile["cruise_ms"], head),
                      flush=True)
            else:
                print("conditions the simulator's wind is the scenario's in full again",
                      flush=True)
        return self.wind_scale

    def _reload(self):
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            return
        if mtime == self.mtime:
            return
        self.mtime = mtime
        try:
            self.scenario = Scenario.load(self.path)
        except Exception as e:           # half written, or wrong: keep flying the last good one
            print("warning:  the conditions file changed but cannot be read (%s); keeping the "
                  "conditions already in use" % e, flush=True)
            return
        self.wind = self.scenario.wind()
        self.meter.wind = self.wind
        print("conditions changed: %s" % self.describe(), flush=True)

    def _fail(self, e):
        self.failed = "%s: %s" % (e.__class__.__name__, e)
        print("warning:  flight conditions stopped (%s); the flight carries on without them"
              % self.failed, flush=True)

    def summary(self):
        return {"battery_end_pct": round(self.meter.pct, 1),
                "energy_wh": round(self.meter.used_wh, 1), "flown_s": round(self.meter.t, 1),
                "min_reserve_pct": self.reserve, "meets_reserve": self.meter.pct >= self.reserve}

    def close(self):
        if self.log:
            self.log.close()
            self.log = None
