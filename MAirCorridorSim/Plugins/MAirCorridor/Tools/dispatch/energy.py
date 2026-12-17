"""energy.py - how long a drone takes over a route in a given wind, and what is left in its battery.

    Used by compare.py, advisor.py and fly_mission.py --conditions.

WHAT THIS IS FOR. The rule a dispatcher works to is about battery: use the drone only if it will
land with a set reserve. Whether it will depends on the air it flies through. A drone holding
20 m/s over the ground into a 12 m/s headwind is flying at 32 m/s through the air, and the power
to push through air rises steeply with airspeed, so a headwind that adds a few minutes to nothing
can still take most of the battery. This module turns a route, a wind source and an airframe's
figures into time and battery, second by second.

THE MODEL IS SMALL AND STATED:

    power = (base_w + drag_k * airspeed^3 + climb_w_per_ms * climb) * (1 + turbulence_k * gust)

  base_w is what it costs to stay up; drag_k * airspeed^3 is what it costs to go through the air;
  gust is how far the gusts exceed the mean wind, in m/s. The drone holds its ground speed until
  that would need more than max_airspeed_ms, and then it slows.

THE AIRFRAME'S FIGURES ARE ILLUSTRATIVE. The profile in a scenario is a stand-in for a
delivery drone of that class, chosen to give believable numbers; it is not a manufacturer's
data and must not be read as one. Real figures go in the scenario file, not here.

ONE METER FOR THE MODEL AND THE FLIGHT. EnergyMeter is fed positions and gives battery. The fast
model feeds it the planned route; fly_mission.py feeds it the simulator's own positions. So the
number on the dashboard and the number in the flight come from the same arithmetic.

WHY NOT THE SIMULATOR'S OWN BATTERY. Project AirSim's battery drains with rotor power, and its
wind is one vector acting on a very small drag area, so a headwind changes its battery hardly at
all. The flight sets the simulator's battery from this meter instead (set_battery_remaining).

WHAT IT NEVER DOES. It is not a flight dynamics model: no attitude, no rotor, no battery sag or
temperature. It does not decide anything; compare.py applies the policy.
"""
import math

from surveillance.mock import geo

DEFAULT_PROFILE = {
    "name": "delivery drone",
    "cruise_ms": 20.0, "max_airspeed_ms": 34.0,
    "climb_ms": 4.0, "descent_ms": 3.0,
    "battery_wh": 1000.0, "start_pct": 100.0,
    "base_w": 1200.0, "drag_k": 0.075, "climb_w_per_ms": 120.0, "turbulence_k": 0.01,
}


def profile_from(spec):
    profile = dict(DEFAULT_PROFILE)
    profile.update({k: v for k, v in (spec or {}).items()})
    for key in DEFAULT_PROFILE:
        if key != "name":
            profile[key] = float(profile[key])
    if profile["battery_wh"] <= 0.0:
        raise ValueError("the drone's battery_wh must be more than zero")
    return profile


def power_w(profile, airspeed_ms, climb_ms=0.0, gust_excess_ms=0.0):
    """Electrical power in watts at an airspeed and climb rate, in gusts of a given excess."""
    steady = (profile["base_w"] + profile["drag_k"] * airspeed_ms ** 3
              + profile["climb_w_per_ms"] * max(0.0, climb_ms))
    return steady * (1.0 + profile["turbulence_k"] * max(0.0, gust_excess_ms))


def ground_speed(profile, wanted_ms, headwind_ms, crosswind_ms):
    """The ground speed actually held: the one asked for, or less if that needs more airspeed
    than the airframe has. Returns (ground speed, airspeed)."""
    top = profile["max_airspeed_ms"]
    air = math.hypot(wanted_ms + headwind_ms, crosswind_ms)
    if air <= top:
        return wanted_ms, air
    along = math.sqrt(max(0.0, top * top - crosswind_ms * crosswind_ms))
    return max(0.0, along - headwind_ms), top


class EnergyMeter:
    """Battery, from where the drone is and how it is moving. Feed it step by step."""

    def __init__(self, profile, wind):
        self.profile = profile_from(profile)
        self.wind = wind
        self.used_wh = 0.0
        self.t = 0.0
        self.last = None

    @property
    def pct(self):
        p = self.profile
        return p["start_pct"] - 100.0 * self.used_wh / p["battery_wh"]

    def step(self, dt, lon, lat, agl_m, track_deg, ground_ms, climb_ms=0.0, t=None):
        """Account for `dt` seconds flown at this place on this track. Returns the row."""
        self.t = self.t + dt if t is None else t
        wind = self.wind.at(lon, lat, agl_m, self.t)
        head, cross = wind.components(track_deg)
        air = math.hypot(ground_ms + head, cross)
        watts = power_w(self.profile, air, climb_ms, wind.gust_ms - wind.speed_ms)
        self.used_wh += watts * dt / 3600.0
        self.last = {"t": round(self.t, 2), "lon": round(lon, 6), "lat": round(lat, 6),
                     "agl_m": round(agl_m, 1), "ground_ms": round(ground_ms, 2),
                     "airspeed_ms": round(air, 2), "headwind_ms": round(head, 2),
                     "crosswind_ms": round(cross, 2), "wind_ms": round(wind.speed_ms, 2),
                     "wind_from_deg": round(wind.from_deg, 1), "power_w": round(watts, 1),
                     "battery_pct": round(self.pct, 2)}
        return self.last


def route_points(mission, terrain):
    """The mission's route as [(lon, lat, elevation, ground, waypoint)], one for each waypoint."""
    out = []
    for w, _n, _e, _d, elev in mission.legs(terrain):
        ground = terrain.ground_elevation(w.lon, w.lat)
        out.append((w.lon, w.lat, elev, elev if ground is None else ground, w))
    return out


def simulate_drone_trip(mission, terrain, wind, profile, dt=1.0, keep_every=5):
    """Fly the mission on paper. Returns a result dict with a timeline.

    Take-off is a climb straight up at the first waypoint from the ground to its height, the
    route is flown at the lesser of each waypoint's speed and the airframe's cruise, and the
    landing is a descent straight down at the last waypoint."""
    from flightplan import effective_speed
    profile = profile_from(profile)
    points = route_points(mission, terrain)
    if len(points) < 2:
        raise ValueError("the mission needs at least two waypoints to be a trip")
    meter = EnergyMeter(profile, wind)
    rows, state = [], {"t": 0.0, "dist": 0.0, "n": 0, "headwinds": [], "slowed": False,
                       "depleted_at": None, "stalled": False}

    def record(lon, lat, agl, track, ground, climb, phase):
        state["t"] += dt
        row = meter.step(dt, lon, lat, agl, track, ground, climb, state["t"])
        row["phase"] = phase
        row["dist_m"] = round(state["dist"], 1)
        if phase == "cruise":
            state["headwinds"].append(row["headwind_ms"])
        if row["battery_pct"] <= 0.0 and state["depleted_at"] is None:
            state["depleted_at"] = state["t"]
        if state["n"] % keep_every == 0:
            rows.append(row)
        state["n"] += 1
        return row

    first, last = points[0], points[-1]
    track0 = geo.bearing(first[0], first[1], points[1][0], points[1][1])
    # Take-off: straight up.
    height = 0.0
    top = first[2] - first[3]
    while height < top:
        height = min(top, height + profile["climb_ms"] * dt)
        record(first[0], first[1], height, track0, 0.0, profile["climb_ms"], "takeoff")
    # The route.
    for a, b in zip(points, points[1:]):
        length = geo.distance(a[0], a[1], b[0], b[1])
        track = geo.bearing(a[0], a[1], b[0], b[1])
        wanted = min(effective_speed(b[4]), profile["cruise_ms"])
        done = 0.0
        while done < length:
            part = done / length if length else 1.0
            lon, lat = geo.move(a[0], a[1], track, done)
            elev = a[2] + (b[2] - a[2]) * part
            ground = terrain.ground_elevation(lon, lat)
            agl = elev - (a[3] + (b[3] - a[3]) * part if ground is None else ground)
            here = wind.at(lon, lat, agl, state["t"])
            head, cross = here.components(track)
            speed, _ = ground_speed(profile, wanted, head, cross)
            if speed < wanted - 0.05:
                state["slowed"] = True
            if speed < 0.5:
                state["stalled"] = True       # cannot make headway: stop rather than loop
                break
            step = min(speed * dt, length - done)
            done += step
            state["dist"] += step
            climb = (b[2] - a[2]) / max(1.0, length / speed)
            record(lon, lat, agl, track, speed, climb, "cruise")
        if state["stalled"]:
            break
        for _ in range(int(round(float(b[4].hold_s or 0.0) / dt))):
            record(b[0], b[1], b[2] - b[3], track, 0.0, 0.0, "hold")
    # Landing: straight down.
    if not state["stalled"] and mission.land_at_end:
        height = last[2] - last[3]
        while height > 0.0:
            height = max(0.0, height - profile["descent_ms"] * dt)
            record(last[0], last[1], height, track, 0.0, 0.0, "landing")
    if meter.last and (not rows or rows[-1] is not meter.last):
        rows.append(meter.last)

    heads = state["headwinds"] or [0.0]
    end = meter.pct
    arrived = not state["stalled"] and state["depleted_at"] is None
    return {"vehicle": "drone", "name": profile["name"], "synthetic": True,
            "arrived": arrived, "duration_s": round(state["t"], 1),
            "distance_m": round(state["dist"], 1),
            "battery_start_pct": profile["start_pct"], "battery_end_pct": round(end, 1),
            "energy_wh": round(meter.used_wh, 1),
            "mean_headwind_ms": round(sum(heads) / len(heads), 2),
            "max_headwind_ms": round(max(heads), 2),
            "slowed_by_wind": state["slowed"], "could_not_make_headway": state["stalled"],
            "battery_empty_at_s": state["depleted_at"],
            "wind": wind.describe(), "timeline": rows}
