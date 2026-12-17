"""wind.py - the wind along a route: a stand-in for the JOULES along-path forecast.

    Used by energy.py, advisor.py, the dashboard and fly_mission.py --conditions.

WHAT THIS IS FOR. Whether a drone can make a delivery with its reserve intact is mostly a
question about the wind where it flies, not the wind on the ground: how strong it is at flight
height, and how much of it is on the nose. A source here answers one question, "what is the wind
at this place, height and time", and everything else (the headwind along a route, the advisor's
warnings, the energy used, the wind set in the simulator) is worked out from that answer.

THE SOURCE IS A STAND-IN. MockJoulesSource makes its answer from a few numbers in the scenario
file: a surface wind, how it strengthens with height (the usual power law), stretches of the
route where it is stronger or weaker, and changes at set times. It is labelled "mock-joules" and
synthetic. A real forecast source needs only the same at() method.

DIRECTIONS ARE TRUE COMPASS BEARINGS, and a wind is named by where it comes FROM, as a forecast
names it. The level's axes are turned from true north, so nothing here is in the level's frame;
to_frame() makes that conversion through the landscape for the one caller that needs it.

WHAT IT NEVER DOES. It does not model turbulence or flow around buildings: gusts are one number
(gust speed over mean speed). It does not fetch a forecast.
"""
import math

from surveillance.mock import geo

SOURCE = "mock-joules"


class Wind:
    """The wind at one place and time."""
    __slots__ = ("speed_ms", "from_deg", "gust_ms")

    def __init__(self, speed_ms, from_deg, gust_ms=None):
        self.speed_ms = float(speed_ms)
        self.from_deg = float(from_deg) % 360.0
        self.gust_ms = float(speed_ms if gust_ms is None else gust_ms)

    def components(self, track_deg):
        """(headwind, crosswind) in m/s for something travelling on a true track. A headwind is
        positive; a tailwind negative. Crosswind is positive from the right."""
        angle = math.radians(self.from_deg - track_deg)
        return self.speed_ms * math.cos(angle), self.speed_ms * math.sin(angle)

    def toward(self):
        """(north, east) in m/s of the air's own movement over the ground, true axes."""
        to = math.radians(self.from_deg + 180.0)
        return self.speed_ms * math.cos(to), self.speed_ms * math.sin(to)

    def as_dict(self):
        return {"speed_ms": round(self.speed_ms, 2), "from_deg": round(self.from_deg, 1),
                "gust_ms": round(self.gust_ms, 2)}


class WindSource:
    """What a wind source answers. A real forecast adapter subclasses this."""
    name = "wind"
    synthetic = False

    def at(self, lon, lat, agl_m, t_s=0.0):
        raise NotImplementedError

    def describe(self):
        return {"source": self.name, "synthetic": self.synthetic}


class MockJoulesSource(WindSource):
    """Wind from the scenario's own numbers.

        {"surface": {"speed_ms": 7.5, "from_deg": 288, "ref_height_m": 10},
         "shear_exponent": 0.2, "gust_factor": 1.35,
         "segments": [{"from_km": 6, "to_km": 12, "speed_scale": 1.15}],
         "shifts": [{"at_s": 300, "over_s": 60, "from_deg": 250, "speed_scale": 1.2}]}

    `axis` is the straight line the segments are measured along (origin to destination)."""
    name = SOURCE
    synthetic = True

    def __init__(self, spec, axis=None):
        surface = spec.get("surface") or {}
        self.speed = float(surface.get("speed_ms", 0.0))
        self.from_deg = float(surface.get("from_deg", 0.0))
        self.ref_m = max(1.0, float(surface.get("ref_height_m", 10.0)))
        self.shear = float(spec.get("shear_exponent", 0.2))
        self.gust_factor = max(1.0, float(spec.get("gust_factor", 1.0)))
        self.segments = list(spec.get("segments") or [])
        self.shifts = sorted(spec.get("shifts") or [], key=lambda s: float(s.get("at_s", 0.0)))
        self.axis = axis
        self.issued = spec.get("issued", "")

    def describe(self):
        return {"source": self.name, "synthetic": True, "issued": self.issued,
                "stands_for": "JOULES along-path wind forecast"}

    def along_km(self, lon, lat):
        """How far along the origin-to-destination line a point is, in km."""
        if not self.axis:
            return 0.0
        (lon0, lat0), (lon1, lat1) = self.axis
        an, ae = geo.offset(lon0, lat0, lon1, lat1)
        pn, pe = geo.offset(lon0, lat0, lon, lat)
        length = math.hypot(an, ae) or 1.0
        return (pn * an + pe * ae) / length / 1000.0

    def at(self, lon, lat, agl_m, t_s=0.0):
        height = max(2.0, float(agl_m))
        speed = self.speed * (height / self.ref_m) ** self.shear
        direction = self.from_deg
        km = self.along_km(lon, lat)
        for seg in self.segments:
            if float(seg.get("from_km", -1e9)) <= km < float(seg.get("to_km", 1e9)):
                speed *= float(seg.get("speed_scale", 1.0))
                direction += float(seg.get("veer_deg", 0.0))
        for shift in self.shifts:
            # A shift comes in evenly over "over_s" and then stays.
            part = (t_s - float(shift.get("at_s", 0.0))) / max(1.0, float(shift.get("over_s", 60.0)))
            part = max(0.0, min(1.0, part))
            if part <= 0.0:
                continue
            speed *= 1.0 + (float(shift.get("speed_scale", 1.0)) - 1.0) * part
            if "from_deg" in shift:
                direction += geo.turn(direction, float(shift["from_deg"])) * part
        return Wind(speed, direction, speed * self.gust_factor)


def to_frame(terrain, lon, lat, wind):
    """The air's movement as (north, east) in the LEVEL's frame, for World.set_wind_velocity.

    The level's "north" is not true north, and by how much is the landscape's business. So this
    asks the landscape where a point 1 km downwind lands in its frame, and takes the direction
    from that, rather than assuming an angle."""
    ground = terrain.ground_elevation(lon, lat) or 0.0
    lon1, lat1 = geo.move(lon, lat, wind.from_deg + 180.0, 1000.0)
    n0, e0, _ = terrain.ned(lon, lat, ground)
    n1, e1, _ = terrain.ned(lon1, lat1, ground)
    length = math.hypot(n1 - n0, e1 - e0) or 1.0
    return (wind.speed_ms * (n1 - n0) / length, wind.speed_ms * (e1 - e0) / length)


def along_path(points, source, t_of=None):
    """The wind met along a path, for a chart and for the advisor.

    `points` is [(lon, lat, agl_m)], in order. Returns one row for each point after the first:
    distance so far, the wind, and the head and cross components on the track being flown."""
    rows, dist = [], 0.0
    for i, (a, b) in enumerate(zip(points, points[1:])):
        step = geo.distance(a[0], a[1], b[0], b[1])
        if step < 0.01:
            continue
        dist += step
        track = geo.bearing(a[0], a[1], b[0], b[1])
        wind = source.at(b[0], b[1], b[2], t_of(i + 1) if t_of else 0.0)
        head, cross = wind.components(track)
        rows.append({"dist_m": round(dist, 1), "lon": b[0], "lat": b[1], "agl_m": b[2],
                     "track_deg": round(track, 1), "headwind_ms": round(head, 2),
                     "crosswind_ms": round(cross, 2), **wind.as_dict()})
    return rows
