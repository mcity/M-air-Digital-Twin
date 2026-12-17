"""opensky.py - the OpenSky Network, as one source among several.

    Used by adsb.py; not run on its own. OPENSKY.md is the guide to the account and its credits.

WHAT THIS IS FOR. Everything that talks to OpenSky is still adsb.OpenSky: the token, the
credits, the rotation between credentials. This wraps it in the interface every source has
(source.py), so the loop that polls OpenSky is the same loop that polls anything else. It is
kept and maintained; it is not where new work goes.

WHAT IT ADDS TO EACH AIRCRAFT. OpenSky says how each position was got (ADS-B, multilateration,
FLARM, ASTERIX) and adsb.Aircraft used to drop it, so a multilateration fix looked as good as a
GPS one. It is carried here as the track's `surveillance` and in its `quality`.

WHAT IT NEVER DOES. It never turns a failed request into an empty sky: a failure is a Report
with no tracks and the reason, and the last good picture is kept by whoever is polling.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import adsb                                                                         # noqa: E402
from surveillance.model import Track, surveillance_of                               # noqa: E402
from surveillance.source import Report, Source                                      # noqa: E402


class OpenSkySource(Source):
    name = "OpenSky Network"
    kind = "opensky"
    interval = adsb.DEFAULT_INTERVAL
    spends_credits = True

    def __init__(self, credentials=None, quiet=False, rotation="exhaustion", only=None, box=None):
        self.credentials = credentials
        self.quiet = quiet
        self.rotation = rotation
        self.only = only
        self.box = box
        self.sky = None

    def open(self):
        if self.sky is None:
            # Looked up on the module each time, not imported by name, so a test can put a
            # stand-in at adsb.OpenSky and have it used.
            self.sky = adsb.OpenSky(self.credentials, quiet=self.quiet, rotation=self.rotation,
                                    only=self.only)
        return self.sky

    def poll(self, now):
        sky = self.open()
        aircraft, server_time = sky.states(self.box)
        if server_time is None:
            return Report(None, error=sky.last_error or "the request failed",
                          credits_left=sky.credits_left)
        tracks = []
        for craft in aircraft:
            how = surveillance_of(craft.position_source)
            tracks.append(Track.from_aircraft(
                craft, source=self.kind, surveillance=how or "adsb",
                ids={"icao24": craft.icao24, "callsign": craft.callsign},
                quality={"position_source": how,
                         "position_source_known": how is not None}))
        return Report(tracks, server_time=server_time, credits_left=sky.credits_left)
