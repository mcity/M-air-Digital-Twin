"""encounters.py - an intruder put exactly where a test wants it, relative to the drone.

    Used by mock/generator.py, sources/mock.py and fly_mission.py; not run on its own.

WHAT THIS IS FOR. Background traffic shows whether a system copes with a busy sky. A test of
whether it sees ONE aircraft in time needs that aircraft in a known place: head-on at a
kilometre and a hundred feet above, or overtaking from behind on the left. An encounter in a
scenario file says where the intruder starts relative to the ownship and what it does:

    "encounters": [{"id": "head-on-1", "start_s": 30, "type": "ga_transit",
                    "relative_bearing_deg": 0, "range_m": 1000, "above_m": 30.48,
                    "speed_ms": 50, "aim": "intercept", "duration_s": 120}]

    relative_bearing_deg   where it starts, measured clockwise from the way the ownship is
                           going: 0 is dead ahead, 90 off the right wing, 180 behind
    range_m, above_m       how far away across the ground, and how much higher (negative: lower)
    aim                    "intercept" (the default) flies the course that would bring it over
                           the ownship if neither turned; "reciprocal" flies the opposite of
                           the ownship's track; a number is a true track in degrees
    speed_ms, climb_ms     its speed, and a climb rate if it is not to fly level
    duration_s             how long it flies before it is removed

It flies straight from there. It does not react: it is the thing to be avoided, not a pilot.

WHERE THE OWNSHIP IS comes from one of two places. MissionTimeline works it out from a mission
file, for the planner and for a check with no simulator. OwnshipFromPose takes the drone's real
position as the simulator reports it, during a flight.

WHAT IT NEVER DOES. It never steers the ownship or tells the simulator anything. And every
intruder it places is synthetic and says so, with the encounter's id on its track.
"""

import math

from . import geo


def place(entry, spec, ownship):
    """Where an encounter's intruder starts and which way it goes, given the ownship now."""
    bearing = (ownship["track"] + float(entry.get("relative_bearing_deg", 0.0))) % 360.0
    lon, lat = geo.move(ownship["lon"], ownship["lat"], bearing, float(entry.get("range_m", 1000.0)))
    speed = float(entry.get("speed_ms", sum(spec["speed_ms"]) / 2.0))
    aim = entry.get("aim", "intercept")
    if isinstance(aim, (int, float)) and not isinstance(aim, bool):
        track = float(aim) % 360.0
    elif aim == "reciprocal":
        track = (ownship["track"] + 180.0) % 360.0
    elif aim == "intercept":
        track = intercept_track(lon, lat, speed, ownship)
    else:
        raise ValueError("an encounter's aim is \"intercept\", \"reciprocal\" or a track in "
                         "degrees, not %r" % (aim,))
    start = {"lon": lon, "lat": lat, "alt": ownship["alt"] + float(entry.get("above_m", 0.0)),
             "speed": speed, "cruise": speed, "track": track, "route": []}
    start["climb"] = float(entry.get("climb_ms", 0.0))
    return start


def intercept_track(lon, lat, speed, ownship):
    """The true track from (lon, lat) at `speed` that meets the ownship if it holds its course.

    The ownship is at r from the intruder and moving at v. They meet after time t where
    |r + v t| = speed * t, which is a quadratic in t; the earliest positive answer is the one.
    When there is none (the intruder is too slow to catch it) it simply points at where the
    ownship is now, which is the best that can be done."""
    north, east = geo.offset(lon, lat, ownship["lon"], ownship["lat"])
    heading = math.radians(ownship["track"])
    vn, ve = ownship["speed"] * math.cos(heading), ownship["speed"] * math.sin(heading)
    a = vn * vn + ve * ve - speed * speed
    b = 2.0 * (north * vn + east * ve)
    c = north * north + east * east
    t = None
    if abs(a) < 1e-9:
        if abs(b) > 1e-9 and -c / b > 0.0:
            t = -c / b
    else:
        root = b * b - 4.0 * a * c
        if root >= 0.0:
            times = [x for x in ((-b - math.sqrt(root)) / (2.0 * a),
                                 (-b + math.sqrt(root)) / (2.0 * a)) if x > 0.0]
            t = min(times) if times else None
    if t is None:
        return math.degrees(math.atan2(east, north)) % 360.0
    return math.degrees(math.atan2(east + ve * t, north + vn * t)) % 360.0


class MissionTimeline:
    """Where a mission's drone is planned to be at each moment, from the mission file alone.

    Timed the way flightplan.Mission.duration_s times it: each leg at the speed of the waypoint
    it flies to (as the airframe will really fly it), then that waypoint's hold. Good enough to
    place an intruder for the planner's map or an offline check; during a real flight the real
    position is used instead (OwnshipFromPose)."""

    def __init__(self, mission, terrain):
        from flightplan import effective_speed
        self.points = []              # (time arriving, time leaving, lon, lat, height)
        t = 0.0
        previous = None
        for w in mission.waypoints:
            height = w.elevation(terrain)
            if height is None:
                raise ValueError("%s is outside the landscape" % (w.name or "a waypoint"))
            if previous is not None:
                span = math.hypot(geo.distance(previous[0], previous[1], w.lon, w.lat),
                                  height - previous[2])
                t += span / effective_speed(w)
            self.points.append((t, t + float(w.hold_s or 0.0), w.lon, w.lat, height))
            t += float(w.hold_s or 0.0)
            previous = (w.lon, w.lat, height)
        self.duration = t

    def __call__(self, t):
        """(lon, lat, height, track_deg, speed_ms) at time t, or None for a mission with no
        waypoints. Before the start it is at the first waypoint, after the end at the last."""
        if not self.points:
            return None
        if t <= self.points[0][1] or len(self.points) == 1:
            first = self.points[0]
            track = 0.0 if len(self.points) == 1 else geo.bearing(
                first[2], first[3], self.points[1][2], self.points[1][3])
            return first[2], first[3], first[4], track, 0.0
        for a, b in zip(self.points, self.points[1:]):
            track = geo.bearing(a[2], a[3], b[2], b[3])
            if t < b[0]:
                part = (t - a[1]) / max(1e-9, b[0] - a[1])
                ground = geo.distance(a[2], a[3], b[2], b[3])
                lon, lat = geo.move(a[2], a[3], track, ground * part)
                return (lon, lat, a[4] + (b[4] - a[4]) * part, track,
                        ground / max(1e-9, b[0] - a[1]))
            if t <= b[1]:
                return b[2], b[3], b[4], track, 0.0
        last = self.points[-1]
        return last[2], last[3], last[4], track, 0.0


class OwnshipFromPose:
    """The drone's own position during a flight, turned into what an encounter is placed by.

    The simulator reports north, east and down in the level's frame. Longitude, latitude and
    height come back through flightplan.Terrain, the same conversions everything else uses and
    the only place the level's axes are known. Track and speed are measured from how the
    position has moved, over at least half a second so that noise is not read as a heading."""

    def __init__(self, terrain):
        self.terrain = terrain
        self.last = None              # (t, lon, lat)
        self.state = None

    def report(self, north, east, down, t):
        lon, lat = self.terrain.lonlat_from_ned(north, east)
        height = self.terrain.elevation_from_down(down)
        track, speed = (self.state[3], self.state[4]) if self.state else (0.0, 0.0)
        if self.last is None:
            self.last = (t, lon, lat)
        elif t - self.last[0] >= 0.5:
            moved = geo.distance(self.last[1], self.last[2], lon, lat)
            speed = moved / (t - self.last[0])
            if moved > 0.5:
                track = geo.bearing(self.last[1], self.last[2], lon, lat)
            self.last = (t, lon, lat)
        self.state = (lon, lat, height, track, speed)
        return self.state

    def __call__(self, t):
        return self.state
