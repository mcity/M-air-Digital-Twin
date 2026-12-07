"""recorder.py - every update, kept, one a line.

    Used by adsb.py (--record) and fly_mission.py; not run on its own.

WHAT THIS IS FOR. A recording is how a flight's traffic is looked at afterwards and how it is
played back (sources/replay.py). Each line is one update exactly as it was written to the
snapshot, in the "maircorridor-traffic/2" format, so a replay has everything a live feed had.

THE FIRST LINE OF A SESSION says where the traffic came from: the source, and for generated
traffic the scenario and the seed that will make it again. A replay passes over that line.

WHAT IT NEVER DOES. It never records a third-party feed unless it was asked to: nothing calls
this without a --record on the command line. A recording of someone else's data stays on this
computer; it is not for the repository, a release or the dataset.
"""

import io
import json

HEADER_FORMAT = "maircorridor-traffic-record/1"


class Recorder:
    def __init__(self, path, source=None, also=None):
        self.path = path
        self.f = io.open(path, "a", encoding="utf-8", newline="\n")
        header = {"format": HEADER_FORMAT}
        if source is not None:
            header.update(source.describe())
        if also:
            header.update(also)
        self._line(header)

    def _line(self, row):
        self.f.write(json.dumps(row) + "\n")
        self.f.flush()

    def write(self, payload):
        self._line(payload)

    def close(self):
        if self.f:
            self.f.close()
            self.f = None
