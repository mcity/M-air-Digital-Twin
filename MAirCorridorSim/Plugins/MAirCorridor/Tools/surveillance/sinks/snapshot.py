"""snapshot.py - the file the level reads.

    Used by fly_mission.py; adsb.py writes the same file through the same two functions.

WHAT THIS IS FOR. The M-Air Live Traffic actor in the level reads one JSON file on a timer and
draws what is in it. That file is the whole boundary between Python and Unreal, and it stays the
boundary: this writes it, replaced in one step so the level never reads half of one
(adsb.write_snapshot), and stamped so generated traffic is not taken for stale
(adsb.for_the_level).

WHAT IT NEVER DOES. It never sends the picture anywhere but a file on this computer.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import adsb                                                                         # noqa: E402

# Where the level's actor looks unless it is told otherwise, and where the planner writes.
DEFAULT_PATH = adsb.level_snapshot_path()


class SnapshotSink:
    def __init__(self, path=None):
        self.path = path or DEFAULT_PATH
        self.error = None

    def write(self, payload):
        try:
            adsb.write_snapshot(self.path, adsb.for_the_level(payload))
            self.error = None
        except OSError as e:
            self.error = "cannot write %s: %s" % (self.path, e)
        return self.error is None

    def close(self):
        pass
