"""challenges.py - adverse conditions added on purpose, to see how the team responds.

    Used by the dashboard and by tests.

WHAT THIS IS FOR. A twin earns its keep when it can make a bad day on request. Each challenge
here is one named change to a scenario: a stronger wind, a rapid wind shift part-way, a swarm of
drones that should not be there, a medical helicopter arriving at the hospital as the drone
does, observation nodes that have failed, a jammer near the route. Applying one gives a new
scenario; the models, the advisor and the picture are then worked out again from it like any
other, so a challenge shows up everywhere it should and nowhere by special case.

A CHALLENGE CHANGES THE SCENARIO, NOT THE MODELS. Stronger wind edits the wind numbers. A swarm
adds written drones to the traffic. A failed node goes in "nodes_down". What was applied is
listed under "challenges" so the screen can show it and take it off again.

WHAT IS AND IS NOT SIMULATED. Wind challenges change the battery and time. Traffic challenges
put generated aircraft on the picture, where the advisor and the nodes treat them like any
other. A jammer is a zone on the map and an advisor warning ONLY: nothing here degrades GNSS, in
the model or in the simulator, and the finding says so.

WHAT IT NEVER DOES. Nothing is transmitted or sent anywhere. Every aircraft added is generated,
labelled synthetic, and has an identifier that cannot be a real one's (it begins SIM).
"""
import copy
import math

from surveillance.mock import geo

CATALOG = [
    {"type": "wind_stronger", "label": "Stronger wind",
     "description": "Scale the forecast wind speed.",
     "params": {"scale": {"label": "Times", "default": 1.3, "min": 0.5, "max": 2.5, "step": 0.1}}},
    {"type": "wind_shift", "label": "Rapid wind shift",
     "description": "The wind swings to a new direction and strength part-way through the flight.",
     "params": {"at_min": {"label": "Minutes after launch", "default": 5, "min": 0, "max": 30, "step": 1},
                "from_deg": {"label": "New direction (from, deg)", "default": 290, "min": 0, "max": 359, "step": 5},
                "speed_scale": {"label": "Speed times", "default": 1.4, "min": 0.2, "max": 2.5, "step": 0.1}}},
    {"type": "rogue_swarm", "label": "Rogue drone swarm",
     "description": "Uncoordinated drones crossing the route at flight height.",
     "params": {"count": {"label": "Drones", "default": 6, "min": 1, "max": 12, "step": 1},
                "at_km": {"label": "Along the route (km)", "default": 9, "min": 0, "max": 40, "step": 0.5}}},
    {"type": "crewed_aircraft", "label": "Medical helicopter (Survival Flight stand-in)",
     "description": "A crewed helicopter inbound to the hospital helipad, crossing the route.",
     "params": {"start_min": {"label": "Appears after (min)", "default": 0, "min": 0, "max": 30, "step": 1}}},
    {"type": "node_down", "label": "Failed observation node",
     "description": "Take one or more ground sensor nodes out of service.",
     "params": {"ids": {"label": "Node ids", "default": "N2", "text": True}}},
    {"type": "jammer", "label": "Jammer (zone only)",
     "description": "A GNSS interference zone on the route. Shown and flagged; its effect is not simulated.",
     "params": {"at_km": {"label": "Along the route (km)", "default": 12, "min": 0, "max": 40, "step": 0.5},
                "radius_m": {"label": "Radius (m)", "default": 1200, "min": 100, "max": 5000, "step": 100}}},
]
TYPES = {c["type"]: c for c in CATALOG}


def _params(kind, given):
    out = {}
    for key, spec in TYPES[kind]["params"].items():
        value = (given or {}).get(key, spec["default"])
        if not spec.get("text"):
            value = max(spec["min"], min(spec["max"], float(value)))
        out[key] = value
    return out


def _along(scenario, km, side_m=0.0):
    """The point so far along the origin-to-destination line, and the line's bearing."""
    (lon0, lat0), (lon1, lat1) = scenario.axis()
    bearing = geo.bearing(lon0, lat0, lon1, lat1)
    km = min(km, geo.distance(lon0, lat0, lon1, lat1) / 1000.0)
    lon, lat = geo.move(lon0, lat0, bearing, km * 1000.0)
    if side_m:
        lon, lat = geo.move(lon, lat, bearing + 90.0, side_m)
    return lon, lat, bearing


def _flight_height(scenario, terrain, lon, lat):
    """The height above the datum the drone flies at near a point: ground plus its height."""
    ground = terrain.ground_elevation(lon, lat)
    mission = scenario.mission()
    agl = mission.waypoints[0].height if mission.waypoints else 100.0
    return (250.0 if ground is None else ground) + float(agl)


def apply(scenario, kind, params=None, terrain=None):
    """A copy of the scenario with one challenge added. Raises ValueError on a bad one."""
    if kind not in TYPES:
        raise ValueError("'%s' is not a challenge. They are: %s" % (kind, ", ".join(TYPES)))
    p = _params(kind, params)
    out = scenario.copy()
    data = out.data
    serial = len(data.get("challenges") or []) + 1
    note = {"id": "c%d" % serial, "type": kind, "label": TYPES[kind]["label"], "params": p}

    if kind == "wind_stronger":
        surface = data["wind"].setdefault("surface", {})
        surface["speed_ms"] = round(float(surface.get("speed_ms", 0.0)) * p["scale"], 2)
        note["summary"] = "Wind speed x%.1f" % p["scale"]

    elif kind == "wind_shift":
        data["wind"].setdefault("shifts", []).append(
            {"at_s": p["at_min"] * 60.0, "over_s": 45.0, "from_deg": p["from_deg"],
             "speed_scale": p["speed_scale"]})
        note["summary"] = ("Wind swings to %03.0f deg, x%.1f, %d min after launch"
                           % (p["from_deg"], p["speed_scale"], p["at_min"]))

    elif kind == "rogue_swarm":
        if terrain is None:
            raise ValueError("a swarm needs the landscape, to fly at the drone's height")
        extra = data.setdefault("extra_traffic", [])
        count = int(p["count"])
        for i in range(count):
            # Each one crosses the route and comes back, spread 150 m apart along it.
            along = p["at_km"] + (i - (count - 1) / 2.0) * 0.15
            side = 700.0 if i % 2 == 0 else -700.0
            a = _along(out, along, side)
            b = _along(out, along + 0.2, -side)
            height = _flight_height(out, terrain, a[0], a[1]) + (i % 3 - 1) * 15.0
            extra.append({"type": "drone_part107", "start_s": 5.0 * i, "speed_ms": 12.0,
                          "uas_id": "SIMROGUE%04d" % (serial * 100 + i),
                          "route": [[a[0], a[1], height], [b[0], b[1], height],
                                    [a[0], a[1], height], [b[0], b[1], height],
                                    [a[0], a[1], height]],
                          "challenge": note["id"]})
        note["summary"] = "%d drones crossing the route near km %.1f" % (count, p["at_km"])

    elif kind == "crewed_aircraft":
        if terrain is None:
            raise ValueError("an aircraft needs the landscape, for its heights")
        to = scenario.request["to"]
        pad = data.get("helipad") or to
        ground = terrain.ground_elevation(pad["lon"], pad["lat"]) or 260.0
        # In from the south-east, low, across the last kilometres of the drone's route.
        start = geo.move(pad["lon"], pad["lat"], 135.0, 14000.0)
        mid = geo.move(pad["lon"], pad["lat"], 120.0, 2500.0)
        data.setdefault("extra_traffic", []).append(
            {"type": "helicopter_medevac", "start_s": p["start_min"] * 60.0, "speed_ms": 62.0,
             "callsign": "SIMSF%d" % serial,
             "route": [[start[0], start[1], ground + 450.0], [mid[0], mid[1], ground + 200.0],
                       [pad["lon"], pad["lat"], ground + 30.0, 20.0]],
             "challenge": note["id"]})
        note["summary"] = "Helicopter inbound to the helipad near %s" % to.get("name", "the destination")

    elif kind == "node_down":
        ids = [s.strip() for s in str(p["ids"]).replace(";", ",").split(",") if s.strip()]
        known = {n["id"] for n in scenario.nodes().nodes}
        unknown = [i for i in ids if i not in known]
        if unknown or not ids:
            raise ValueError("no observation node called %s; the nodes are %s"
                             % (", ".join(unknown) or "(nothing)", ", ".join(sorted(known))))
        down = data.setdefault("nodes_down", [])
        down.extend(i for i in ids if i not in down)
        note["params"]["ids"] = ",".join(ids)
        note["summary"] = "Node%s %s out of service" % ("" if len(ids) == 1 else "s", ", ".join(ids))

    elif kind == "jammer":
        lon, lat, _ = _along(out, p["at_km"])
        data.setdefault("jammers", []).append(
            {"id": note["id"], "name": "Reported GNSS interference", "lon": round(lon, 6),
             "lat": round(lat, 6), "radius_m": p["radius_m"], "simulated_effect": False})
        note["summary"] = "Interference zone, %.0f m radius, near km %.1f" % (p["radius_m"], p["at_km"])

    data.setdefault("challenges", []).append(note)
    return out


def traffic_scenario(scenario, ambulance_entry=None):
    """The traffic scenario to generate from: the scenario's file, plus aircraft added by
    challenges, plus the ambulance on the road when an entry for it is given.

    Returned as a dict (surveillance's MockSource takes one), never written back to the file."""
    from surveillance.sources.mock import load_scenario
    path = scenario.traffic_path
    base = copy.deepcopy(load_scenario(path)) if path else {
        "format": "maircorridor-scenario/1", "name": "dispatch", "seed": 1, "sites": {},
        "background": []}
    aircraft = list(base.get("aircraft") or [])
    for entry in scenario.data.get("extra_traffic") or []:
        aircraft.append({k: v for k, v in entry.items() if k != "challenge"})
    if ambulance_entry:
        aircraft.append(ambulance_entry)
    base["aircraft"] = aircraft
    return base


def _keep(points, tolerance_m):
    """Which points of a line to keep so that it strays no more than a tolerance (Douglas and
    Peucker's way): a straight road becomes one long leg and a bend keeps its shape."""
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last - first < 2:
            continue
        a, b = points[first], points[last]
        bn, be = geo.offset(a[0], a[1], b[0], b[1])
        length = math.hypot(bn, be)
        worst, where = 0.0, None
        for i in range(first + 1, last):
            pn, pe = geo.offset(a[0], a[1], points[i][0], points[i][1])
            off = math.hypot(pn, pe) if length < 0.01 else abs(pn * be - pe * bn) / length
            if off > worst:
                worst, where = off, i
        if where is not None and worst > tolerance_m:
            keep.add(where)
            stack.extend(((first, where), (where, last)))
    return sorted(keep)


def ambulance_entry(route, profile, terrain, start_s=None, tolerance_m=6.0, longest_m=400.0):
    """The ambulance as a written ground vehicle for the traffic generator, so the level and the
    map show it driving the road route at the speeds roads.py gives it.

    The road is thinned to the points that give it its shape, because the generator steers
    toward each point in turn and loses time on a line of many short legs. Each leg is driven at
    the speed that takes the same time as the road pieces it replaces."""
    from dispatch.roads import ambulance_from, speed_on
    profile = ambulance_from(profile)
    line = [route.pieces[0]["a"]] + [p["b"] for p in route.pieces]
    kept = _keep(line, tolerance_m)
    # A very long straight is still cut up, so the height follows the ground.
    marks = []
    for a, b in zip(kept, kept[1:]):
        marks.append(a)
        span = sum(p["length_m"] for p in route.pieces[a:b])
        parts = int(span // longest_m)
        marks.extend(a + (b - a) * k // (parts + 1) for k in range(1, parts + 1))
    marks = sorted(set(marks + [kept[-1]]))

    def height(point):
        ground = terrain.ground_elevation(point[0], point[1])
        return round((250.0 if ground is None else ground) + 1.5, 1)

    points = [[line[0][0], line[0][1], height(line[0])]]
    for a, b in zip(marks, marks[1:]):
        pieces = route.pieces[a:b]
        seconds = sum(p["length_m"] / speed_on(p, profile) for p in pieces)
        metres = sum(p["length_m"] for p in pieces)
        points.append([line[b][0], line[b][1], height(line[b]),
                       round(metres / max(0.1, seconds), 2)])
    return {"type": "ground_vehicle", "callsign": "SIMAMB1",
            "start_s": profile["depart_delay_s"] if start_s is None else float(start_s),
            "speed_ms": points[1][3], "route": points}
