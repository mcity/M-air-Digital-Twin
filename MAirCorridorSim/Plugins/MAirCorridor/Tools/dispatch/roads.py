"""roads.py - the road route, the congestion on it, and how long an ambulance takes to drive it.

    Used by compare.py, advisor.py and the dashboard.

WHAT THIS IS FOR. The alternative to the drone is a vehicle on the road, and its time depends on
which roads and how busy they are. The route is real: it was worked out once from the corridor's
OpenStreetMap extract by build_road_route.py and is shipped as a small file. The congestion on
it is a STAND-IN for a live traffic service (the plan is Google traffic data): a few entries in
the scenario file saying how much slower than free flow a stretch is running.

    "congestion": [{"from_km": 9.5, "to_km": 13.0, "factor": 0.55, "note": "Washtenaw Ave"}]

  factor is the share of free-flow speed being made there (1 is clear, 0.5 is half speed).

THE AMBULANCE is a few numbers too: how much faster than the posted speed it runs on an open road
with lights and siren, how much of a queue it gets past, a top speed, and the time to load at one
end and hand over at the other. They are illustrative, like the drone's.

WHAT IT NEVER DOES. It does not call a routing or traffic service, and it does not model
junctions, signals or other vehicles. The ambulance moves along the line at a speed set by the
road and the congestion entry it is in.
"""
import io
import json
import math

from surveillance.mock import geo

SOURCE = "mock-road-traffic"

DEFAULT_AMBULANCE = {
    "name": "ambulance", "speed_factor": 1.2, "congestion_relief": 0.5, "max_ms": 36.0,
    "depart_delay_s": 60.0, "arrive_delay_s": 30.0,
}

LEVELS = ((0.85, "clear"), (0.6, "moderate"), (0.35, "heavy"), (0.0, "stopped"))


def level_of(factor):
    for least, name in LEVELS:
        if factor >= least:
            return name
    return LEVELS[-1][1]


class RoadRoute:
    """A route as short pieces, each with its road, its free-flow speed and its congestion."""

    def __init__(self, data, congestion=()):
        self.data = data
        self.congestion = [dict(c) for c in congestion]
        self.pieces = []              # dicts: a, b (lon, lat), start_m, length_m, road, class, ...
        dist = 0.0
        for seg in data["segments"]:
            for a, b in zip(seg["points"], seg["points"][1:]):
                length = geo.distance(a[0], a[1], b[0], b[1])
                if length < 0.01:
                    continue
                factor, note = self._factor(dist + 0.5 * length, seg.get("name", ""))
                self.pieces.append({"a": a, "b": b, "start_m": dist, "length_m": length,
                                    "road": seg.get("name", ""), "class": seg.get("class", ""),
                                    "free_ms": float(seg["speed_ms"]), "factor": factor,
                                    "level": level_of(factor), "note": note})
                dist += length
        self.length_m = dist

    @classmethod
    def load(cls, path, congestion=()):
        with io.open(path, encoding="utf-8") as f:
            return cls(json.load(f), congestion)

    def _factor(self, at_m, road):
        factor, note = 1.0, ""
        for entry in self.congestion:
            if "road" in entry and entry["road"] != road:
                continue
            if not float(entry.get("from_km", -1e9)) * 1000.0 <= at_m < \
                    float(entry.get("to_km", 1e9)) * 1000.0:
                continue
            if float(entry.get("factor", 1.0)) < factor:
                factor, note = float(entry["factor"]), entry.get("note", "")
        return max(0.05, min(1.0, factor)), note

    def describe(self):
        return {"source": SOURCE, "synthetic": True, "stands_for": "live road traffic data",
                "route_from": self.data.get("source"), "attribution": self.data.get("attribution")}

    def free_flow_s(self):
        return sum(p["length_m"] / p["free_ms"] for p in self.pieces)

    def traffic_s(self):
        """Time for an ordinary vehicle in this congestion."""
        return sum(p["length_m"] / (p["free_ms"] * p["factor"]) for p in self.pieces)

    def coloured(self):
        """The route as runs of one congestion level, for drawing: [{"level", "points", ...}]."""
        runs = []
        for p in self.pieces:
            if runs and runs[-1]["level"] == p["level"] and runs[-1]["road"] == p["road"]:
                runs[-1]["points"].append(p["b"])
                runs[-1]["length_m"] += p["length_m"]
            else:
                runs.append({"level": p["level"], "factor": round(p["factor"], 2),
                             "road": p["road"], "note": p["note"], "length_m": p["length_m"],
                             "points": [p["a"], p["b"]]})
        for run in runs:
            run["length_m"] = round(run["length_m"], 1)
        return runs

    def points(self):
        return [self.pieces[0]["a"]] + [p["b"] for p in self.pieces] if self.pieces else []


def ambulance_from(spec):
    profile = dict(DEFAULT_AMBULANCE)
    profile.update(spec or {})
    for key in DEFAULT_AMBULANCE:
        if key != "name":
            profile[key] = float(profile[key])
    return profile


def speed_on(piece, profile):
    """The ambulance's speed on one piece of road."""
    relief = profile["congestion_relief"]
    share = piece["factor"] + (1.0 - piece["factor"]) * relief      # what it makes of free flow
    return min(profile["max_ms"], piece["free_ms"] * profile["speed_factor"] * share)


def simulate_ground_trip(route, profile, dt=1.0, keep_every=5):
    """Drive the route on paper. Returns a result dict shaped like the drone's."""
    profile = ambulance_from(profile)
    rows, t, n = [], 0.0, 0
    first = route.pieces[0]

    def keep(lon, lat, speed, dist, piece, phase, force=False):
        nonlocal n
        if force or n % keep_every == 0:
            rows.append({"t": round(t, 2), "lon": round(lon, 6), "lat": round(lat, 6),
                         "ground_ms": round(speed, 2), "dist_m": round(dist, 1),
                         "road": piece["road"], "level": piece["level"], "phase": phase,
                         "track_deg": round(geo.bearing(piece["a"][0], piece["a"][1],
                                                        piece["b"][0], piece["b"][1]), 1)})
        n += 1

    while t < profile["depart_delay_s"]:
        keep(first["a"][0], first["a"][1], 0.0, 0.0, first, "loading")
        t += dt
    for piece in route.pieces:
        speed = speed_on(piece, profile)
        track = geo.bearing(piece["a"][0], piece["a"][1], piece["b"][0], piece["b"][1])
        done = 0.0
        while done < piece["length_m"]:
            lon, lat = geo.move(piece["a"][0], piece["a"][1], track, done)
            keep(lon, lat, speed, piece["start_m"] + done, piece, "driving")
            step = min(speed * dt, piece["length_m"] - done)
            done += step
            t += step / speed
    last = route.pieces[-1]
    stop = t + profile["arrive_delay_s"]
    while t < stop:
        keep(last["b"][0], last["b"][1], 0.0, route.length_m, last, "handover")
        t += dt
    t = stop
    keep(last["b"][0], last["b"][1], 0.0, route.length_m, last, "arrived", force=True)
    driving = t - profile["depart_delay_s"] - profile["arrive_delay_s"]
    return {"vehicle": "ambulance", "name": profile["name"], "synthetic": True, "arrived": True,
            "duration_s": round(t, 1), "driving_s": round(driving, 1),
            "distance_m": round(route.length_m, 1),
            "mean_speed_ms": round(route.length_m / max(1.0, driving), 2),
            "free_flow_s": round(route.free_flow_s(), 1),
            "ordinary_traffic_s": round(route.traffic_s(), 1),
            "road_traffic": route.describe(), "timeline": rows}
