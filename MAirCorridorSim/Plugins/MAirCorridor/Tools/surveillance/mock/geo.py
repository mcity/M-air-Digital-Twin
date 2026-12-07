"""geo.py - short distances on the ground, in metres, for moving generated traffic.

    Used by the mock generator; not run on its own.

WHY THIS AND NOT THE LANDSCAPE'S PROJECTION. The generator flies aircraft in longitude and
latitude and reports them the way a transponder does. Putting them into the level's frame is
adsb.py's job, through flightplan.Terrain, exactly as for a real aircraft. So the generator needs
only "so many metres on such a bearing from here", and it uses the same flat-earth step
adsb.Aircraft.project uses for dead reckoning: good to well under a metre a kilometre at this
latitude, over steps of a few tens of metres.

WHAT IT NEVER DOES. It never produces a position in the level's axes. Nothing here knows which
way the landscape was laid out.
"""

import math

M_PER_DEG = 111320.0          # the same figure adsb.Aircraft.project uses


def _east_scale(lat):
    return M_PER_DEG * max(0.05, math.cos(math.radians(lat)))


def move(lon, lat, bearing_deg, metres):
    """The point so many metres from here on a true bearing."""
    heading = math.radians(bearing_deg)
    new_lat = lat + metres * math.cos(heading) / M_PER_DEG
    return lon + metres * math.sin(heading) / _east_scale(new_lat), new_lat


def offset(lon0, lat0, lon1, lat1):
    """(north, east) in metres from the first point to the second."""
    return (lat1 - lat0) * M_PER_DEG, (lon1 - lon0) * _east_scale(lat1)


def distance(lon0, lat0, lon1, lat1):
    return math.hypot(*offset(lon0, lat0, lon1, lat1))


def bearing(lon0, lat0, lon1, lat1):
    north, east = offset(lon0, lat0, lon1, lat1)
    return math.degrees(math.atan2(east, north)) % 360.0


def turn(from_deg, to_deg):
    """The shorter way round from one bearing to another, in degrees, left negative."""
    return (to_deg - from_deg + 180.0) % 360.0 - 180.0
