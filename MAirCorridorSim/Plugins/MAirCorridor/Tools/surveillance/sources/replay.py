"""replay.py - a recorded feed played back, as a source like any other.

    Used by adsb.py (--replay) and by the planner's Replay button; not run on its own.

WHAT THIS IS FOR. Working on any of this with no network, no credits spent and the same traffic
every time. A recording is the JSON lines file adsb.py --record writes: one update a line.

WHY THERE IS ONE OF THESE. There used to be two replays. The command line's kept the recorded
pace and marked what it wrote as replayed; the planner's ignored the pace, went round for ever
and marked nothing. They are this one class now, so a recording behaves the same wherever it is
played: at the pace it was recorded (divided by `speed`), every update marked "replayed": true
with the time it was recorded at, and every track rebuilt from its raw fields so the frame is
worked out against the landscape that is loaded NOW.

Both formats replay: a /1 recording made before tracks carried a source, and a /2 one.

WHAT IT NEVER DOES. It never passes a recording off as live. The update says "replayed", each
track says "replayed", and a track that was generated when it was recorded is still "synthetic".
"""

import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from surveillance.model import tracks_from_payload                                  # noqa: E402
from surveillance.source import Report, Source                                      # noqa: E402

# A gap longer than this in a recording is a recording that was stopped and started again, not
# five minutes anybody wants to sit through.
LONGEST_GAP_S = 300.0


def read_rows(path):
    """Every update in a recording. Lines that are not updates (the header) are passed over."""
    rows = []
    with io.open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("TRAFFIC "):
                line = line[8:]
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("aircraft"), list):
                rows.append(row)
    return rows


class ReplaySource(Source):
    kind = "replay"
    interval = 1.0

    def __init__(self, path, speed=1.0, loop=False):
        self.path = path
        self.speed = float(speed)
        self.loop = loop
        self.rows = None
        self.at = 0
        self.name = "replay of %s" % os.path.basename(path)

    def open(self):
        if self.rows is None:
            try:
                rows = read_rows(self.path)
            except OSError as e:
                raise OSError("cannot replay %s: %s" % (self.path, e))
            if not rows:
                raise ValueError("nothing to replay in %s" % self.path)
            self.rows = rows
            self.synthetic = any(r.get("synthetic") for r in rows)
        return self

    def poll(self, now):
        self.open()
        if self.at >= len(self.rows):
            return Report(None, done=True)
        row = self.rows[self.at]
        self.at += 1
        wait, done = 0.0, False
        if self.at < len(self.rows):
            gap = (self.rows[self.at].get("fetched", 0) or 0) - (row.get("fetched", 0) or 0)
            if self.speed > 0 and 0 < gap < LONGEST_GAP_S:
                wait = gap / self.speed
        elif self.loop:
            self.at = 0
            wait = self.interval
        else:
            done = True
        return Report(tracks_from_payload(row, now), server_time=row.get("server_time"),
                      sim_time=row.get("sim_time"), wait=wait, done=done,
                      extra={"replayed": True, "recorded_at": row.get("fetched"),
                             "recorded_source": row.get("source"),
                             "recorded_clock": row.get("clock", "wall")})
