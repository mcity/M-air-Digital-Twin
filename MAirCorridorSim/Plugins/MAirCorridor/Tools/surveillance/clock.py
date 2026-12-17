"""clock.py - what time it is, for traffic that may not be running on the computer's clock.

    Used by the sources and by adsb.Picture; not run on its own.

WHY THERE IS MORE THAN ONE. Real traffic happens in real time. Generated traffic has to happen
in the SIMULATOR's time: a scene that is stepped, paused or run faster than real time must take
its traffic with it, or an encounter set up to happen forty seconds into a flight happens
somewhere else. And a test wants a clock it moves by hand, so that two runs are the same run.

Every clock answers now() in seconds and says what kind it is: "wall" for seconds since 1970, or
"sim" for seconds since the traffic started. The kind is written into each update so a reader
knows which it is looking at.

WHAT IT NEVER DOES. It never connects to the simulator. The simulator serves one client at a
time, so the simulated time is HANDED to ExternalClock by whichever program owns that connection
(fly_mission.py reads it off every pose message).
"""

import threading
import time


class WallClock:
    """The computer's clock. What a live feed runs on."""
    kind = "wall"

    def now(self):
        return time.time()


class PacedClock:
    """Seconds since it was made, at some multiple of real time.

    For generated traffic when nothing else is keeping time, the planner's map for one. Smooth,
    and NOT repeatable to the byte: when it is asked depends on the computer. ManualClock is the
    repeatable one."""
    kind = "sim"

    def __init__(self, speed=1.0, start=0.0):
        self.speed = float(speed)
        self.start = float(start)
        self.began = time.monotonic()

    def now(self):
        return self.start + (time.monotonic() - self.began) * self.speed


class ManualClock:
    """A clock that moves only when told to. Tests, and the command line's generated traffic."""
    kind = "sim"

    def __init__(self, start=0.0):
        self.t = float(start)

    def now(self):
        return self.t

    def advance(self, seconds):
        self.t += float(seconds)
        return self.t

    def set(self, t):
        self.t = float(t)


class ExternalClock:
    """The simulator's clock, as reported by whoever is connected to it.

    The first time reported becomes zero, so traffic starts when the flight does whatever the
    simulator's own counter read at that moment. Time never runs backwards here: a late message
    carrying an older time is ignored."""
    kind = "sim"

    def __init__(self):
        self.origin_ns = None
        self.t = 0.0
        self.lock = threading.Lock()

    def report_ns(self, sim_ns):
        with self.lock:
            if self.origin_ns is None:
                self.origin_ns = int(sim_ns)
            self.t = max(self.t, (int(sim_ns) - self.origin_ns) / 1e9)
            return self.t

    def now(self):
        with self.lock:
            return self.t
