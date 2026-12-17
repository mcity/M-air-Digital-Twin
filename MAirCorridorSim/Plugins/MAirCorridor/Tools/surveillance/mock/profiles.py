"""profiles.py - the kinds of traffic the generator can fly, and the route each kind takes.

    Used by mock/generator.py; not run on its own.

WHAT THIS IS FOR. Generated traffic is only useful if it moves like traffic. Each type here has
the numbers that make it look right (how fast, how steeply it climbs, how tightly it turns) and
a way of drawing a route for one aircraft of that type: a light aircraft flying circuits at Ann
Arbor Municipal, one crossing the corridor, a medevac helicopter going to the hospital helipad,
an airliner into or out of Detroit Metro, a small drone flown under Part 107 near Mcity, which
is the one that broadcasts Remote ID, and a vehicle on the road (written routes only).

THE NUMBERS ARE TYPICAL, NOT MEASURED. They are the round figures a pilot would recognise (a
circuit at 1000 ft above the field, a light aircraft at 90 knots, a standard bank), chosen so
the picture is believable. A scenario file can replace any of them for one line of traffic.

PLACES COME FROM THE SCENARIO, NOT FROM HERE. Where the airport is, which way its runway points
and how high the field is are written in the scenario file's "sites", so nothing about the
corridor is fixed in code and a scenario for somewhere else needs no change here.

WHAT IT NEVER DOES. It does not model an aircraft. There are no aerodynamics, no wind and no
pilot: a route, and limits on how quickly speed, height and heading may change along it.
"""

import math

from . import geo

KT = 0.514444
FT = 0.3048

# surveillance: how this type is seen. "adsb" has an address and a category; "rid" broadcasts
# Remote ID and has an operator. category is the ADS-B emitter category, which picks the model.
# speed_ms and cruise_m are (low, high) and one value is drawn for each aircraft; cruise_m is
# height above the landscape's datum (NAVD88). max_bank_deg and max_turn_deg_s both limit a
# turn, whichever is tighter at the speed flown.
PROFILES = {
    "ga_pattern": {
        "surveillance": "adsb", "category": 2, "route": "pattern", "callsign": "SIMGA",
        "speed_ms": (65 * KT, 90 * KT), "max_climb_ms": 3.5, "max_descent_ms": 3.5,
        "max_bank_deg": 30.0, "max_turn_deg_s": 12.0, "accel_ms2": 1.0, "capture_m": 150.0,
        "pattern_agl_m": 1000 * FT, "pattern_width_m": 1500.0, "pattern_length_m": 2000.0,
        "laps": (2, 5)},
    "ga_transit": {
        "surveillance": "adsb", "category": 2, "route": "transit", "callsign": "SIMGA",
        "speed_ms": (90 * KT, 140 * KT), "cruise_m": (750.0, 1500.0),
        "max_climb_ms": 4.0, "max_descent_ms": 4.0,
        "max_bank_deg": 25.0, "max_turn_deg_s": 6.0, "accel_ms2": 1.0, "capture_m": 300.0},
    "helicopter_medevac": {
        "surveillance": "adsb", "category": 8, "route": "to_site", "callsign": "SIMMED",
        "speed_ms": (110 * KT, 135 * KT), "cruise_m": (450.0, 650.0),
        "max_climb_ms": 6.0, "max_descent_ms": 5.0,
        "max_bank_deg": 30.0, "max_turn_deg_s": 10.0, "accel_ms2": 1.5, "capture_m": 120.0,
        "approach_m": 3500.0, "final_agl_m": 20.0, "final_speed_ms": 25.0},
    "airliner_arrival": {
        "surveillance": "adsb", "category": 4, "route": "to_site", "callsign": "SIMAL",
        "speed_ms": (210 * KT, 250 * KT), "cruise_m": (2400.0, 3600.0),
        "max_climb_ms": 10.0, "max_descent_ms": 9.0,
        "max_bank_deg": 25.0, "max_turn_deg_s": 3.0, "accel_ms2": 1.0, "capture_m": 800.0,
        "approach_m": 18000.0, "approach_agl_m": 900.0, "final_agl_m": 60.0,
        "final_speed_ms": 140 * KT},
    "airliner_departure": {
        "surveillance": "adsb", "category": 4, "route": "from_site", "callsign": "SIMAL",
        "speed_ms": (230 * KT, 270 * KT), "cruise_m": (3000.0, 4200.0),
        "max_climb_ms": 12.0, "max_descent_ms": 9.0,
        "max_bank_deg": 25.0, "max_turn_deg_s": 3.0, "accel_ms2": 1.2, "capture_m": 800.0,
        "start_agl_m": 60.0, "start_speed_ms": 150 * KT},
    "drone_part107": {
        "surveillance": "rid", "category": 14, "route": "local", "callsign": None,
        "speed_ms": (5.0, 15.0), "agl_m": (30.0, 110.0),      # Part 107: 400 ft above ground
        "max_climb_ms": 3.0, "max_descent_ms": 2.5,
        "max_bank_deg": 35.0, "max_turn_deg_s": 45.0, "accel_ms2": 2.5, "capture_m": 12.0,
        "radius_m": 400.0, "launch_radius_m": 250.0, "points": (4, 9),
        "ua_type": "helicopter_or_multirotor"},
    # A vehicle on the road, for a WRITTEN route only (a scenario's "aircraft" list): it has no
    # route of its own to draw, and as background traffic it would cross the box in a straight
    # line. It is reported the way a surface vehicle with a transponder is (emitter category
    # 17), so the level draws it with its ground vehicle shape. Heights on its route are the
    # ground's.
    "ground_vehicle": {
        "surveillance": "adsb", "category": 17, "route": "transit", "callsign": "SIMGV",
        "speed_ms": (10.0, 25.0), "cruise_m": (0.0, 0.0),
        "max_climb_ms": 6.0, "max_descent_ms": 6.0,
        "max_bank_deg": 80.0, "max_turn_deg_s": 120.0, "accel_ms2": 8.0, "capture_m": 10.0},
}


def spec_for(entry):
    """A type's numbers with whatever one line of the scenario replaces."""
    kind = entry.get("type")
    if kind not in PROFILES:
        raise ValueError("'%s' is not a traffic type. The types are: %s"
                         % (kind, ", ".join(sorted(PROFILES))))
    spec = dict(PROFILES[kind])
    for key, value in entry.items():
        if key not in spec or key in ("surveillance", "route", "category"):
            continue
        if isinstance(spec[key], tuple):
            # A range: one number means exactly that, two mean between them.
            pair = tuple(value) if isinstance(value, (list, tuple)) else (value, value)
            if len(pair) != 2 or not all(isinstance(v, (int, float)) for v in pair):
                raise ValueError("%s for %s is one number or [low, high], not %r"
                                 % (key, kind, value))
            value = pair
        spec[key] = value
    spec["type"] = kind
    return spec


def site_for(entry, spec, sites):
    """The place a line of traffic is about, checked, or None for a type that has none."""
    if spec["route"] == "transit":
        return None
    name = entry.get("site")
    if not name or name not in sites:
        raise ValueError("'%s' traffic needs a \"site\" that is listed under \"sites\"; "
                         "got %r" % (spec["type"], name))
    site = sites[name]
    for key in ("lon", "lat", "elevation_m"):
        if not isinstance(site.get(key), (int, float)):
            raise ValueError("site %s has no %s" % (name, key))
    if spec["route"] == "pattern" and not isinstance(site.get("runway_true_deg"), (int, float)):
        raise ValueError("site %s needs \"runway_true_deg\" for circuit traffic" % name)
    return site


def _between(rng, pair):
    low, high = pair
    return low if high <= low else rng.uniform(low, high)


def _on_edge(rng, box, side=None):
    """A point on the box's edge, and which side: where traffic comes in and goes out."""
    west, south, east, north = box
    side = rng.choice("WSEN") if side is None else side
    if side in "WE":
        return (west if side == "W" else east, rng.uniform(south, north)), side
    return (rng.uniform(west, east), south if side == "S" else north), side


def build(spec, site, box, rng):
    """One aircraft of this type: where it starts, how it starts, and the route it will fly.

    A route is a list of (lon, lat, height, speed or None). The aircraft is gone when it reaches
    the end. Everything random comes from `rng`, which belongs to this aircraft alone, so the
    aircraft is the same whenever and in whatever order it is built."""
    speed = _between(rng, spec["speed_ms"])
    how = spec["route"]

    if how == "transit":
        (lon0, lat0), side = _on_edge(rng, box)
        (lon1, lat1), _ = _on_edge(rng, box, rng.choice([s for s in "WSEN" if s != side]))
        height = _between(rng, spec["cruise_m"])
        return {"lon": lon0, "lat": lat0, "alt": height, "speed": speed, "cruise": speed,
                "track": geo.bearing(lon0, lat0, lon1, lat1),
                "route": [(lon1, lat1, height, None)]}

    slon, slat, selev = site["lon"], site["lat"], site["elevation_m"]

    if how == "pattern":
        # Left-hand circuits. `along` is distance down the runway heading, `left` to its left.
        heading = site["runway_true_deg"] % 360.0
        length, width = spec["pattern_length_m"], spec["pattern_width_m"]
        high = selev + spec["pattern_agl_m"]

        def at(along, left, height, leg_speed=None):
            lon, lat = geo.move(slon, slat, heading, along)
            lon, lat = geo.move(lon, lat, heading - 90.0, left)
            return (lon, lat, height, leg_speed)

        lap = [at(length, 0.0, selev + 0.5 * spec["pattern_agl_m"]),      # upwind
               at(length, width, high),                                   # crosswind
               at(-length, width, high),                                  # downwind
               at(-length, 0.0, selev + 0.5 * spec["pattern_agl_m"]),     # base
               at(0.0, 0.0, selev + 15.0, 0.85 * speed)]                  # final, over the runway
        laps = rng.randint(*spec["laps"])
        return {"lon": slon, "lat": slat, "alt": selev + 15.0, "speed": 0.8 * speed,
                "cruise": speed, "track": heading, "route": lap * laps}

    if how == "to_site":
        (lon0, lat0), _ = _on_edge(rng, box)
        height = _between(rng, spec["cruise_m"])
        inbound = geo.bearing(lon0, lat0, slon, slat)
        far = geo.distance(lon0, lat0, slon, slat)
        approach = min(spec["approach_m"], 0.6 * far)
        alon, alat = geo.move(slon, slat, inbound + 180.0, approach)
        approach_height = selev + spec["approach_agl_m"] if "approach_agl_m" in spec else height
        return {"lon": lon0, "lat": lat0, "alt": height, "speed": speed, "cruise": speed,
                "track": inbound,
                "route": [(alon, alat, approach_height, None),
                          (slon, slat, selev + spec["final_agl_m"], spec["final_speed_ms"])]}

    if how == "from_site":
        (lon1, lat1), _ = _on_edge(rng, box)
        return {"lon": slon, "lat": slat, "alt": selev + spec["start_agl_m"],
                "speed": spec["start_speed_ms"], "cruise": speed,
                "track": geo.bearing(slon, slat, lon1, lat1),
                "route": [(lon1, lat1, _between(rng, spec["cruise_m"]), None)]}

    if how == "local":
        # The operator stands still; the drone goes out, wanders and comes back to them.
        olon, olat = geo.move(slon, slat, rng.uniform(0.0, 360.0),
                              spec["launch_radius_m"] * math.sqrt(rng.random()))
        height = selev + _between(rng, spec["agl_m"])
        route = []
        for _ in range(rng.randint(*spec["points"])):
            lon, lat = geo.move(olon, olat, rng.uniform(0.0, 360.0),
                                spec["radius_m"] * math.sqrt(rng.random()))
            route.append((lon, lat, height, None))
        route.append((olon, olat, height, None))
        route.append((olon, olat, selev + 2.0, 2.0))
        return {"lon": olon, "lat": olat, "alt": selev + 2.0, "speed": 0.0, "cruise": speed,
                "track": geo.bearing(olon, olat, route[0][0], route[0][1]), "route": route,
                "operator": (olon, olat, selev)}

    raise ValueError("no route called '%s'" % how)
