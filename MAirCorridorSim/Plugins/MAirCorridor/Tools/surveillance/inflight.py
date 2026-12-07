"""inflight.py - generated traffic during a flight, on the simulator's own clock.

    Used by fly_mission.py (--traffic); not run on its own.

WHAT THIS IS FOR. A scenario flown beside a mission has to keep the simulator's time, not the
room's: a scene that runs at a quarter speed, or is stepped, must take its traffic with it, or
an intruder scripted for thirty seconds into the flight turns up at some other moment. And a
scripted encounter is placed relative to the drone, so it needs the drone's real position.

WHY IT LIVES INSIDE THE FLIGHT. The simulator serves one client at a time, and during a flight
that client is fly_mission.py. So this does not connect to anything. fly_mission.py hands it
every position report it receives, with the simulated time stamped on it, and this does the
rest: moves the generator's clock to that time, tells the generator where the drone is, and once
a simulated second writes the picture where the level reads it and into the flight's folder.

WHAT IS WRITTEN. The snapshot the level's M-Air Live Traffic actor reads; traffic.jsonl in the
flight folder, one update a line, which adsb.py --replay plays back; and remote_id.jsonl, every
Remote ID message the generated drones broadcast, in the receiver contract (rid_contract.py).

WHAT IT NEVER DOES. It never stops a flight. Traffic is an extra, so a failure here is reported
once and the flight carries on without it. And like the rest of this package it never transmits.
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import adsb                                                                         # noqa: E402
from surveillance.clock import ExternalClock                                        # noqa: E402
from surveillance.mock.encounters import OwnshipFromPose                            # noqa: E402
from surveillance.sinks.recorder import Recorder                                    # noqa: E402
from surveillance.sinks.snapshot import SnapshotSink                                # noqa: E402
from surveillance.sources.mock import MockSource                                    # noqa: E402


class FlightTraffic:
    def __init__(self, scenario_path, terrain, out_dir=None, seed=None, snapshot=None,
                 interval=1.0, datum=None):
        self.clock = ExternalClock()
        self.ownship = OwnshipFromPose(terrain)
        self.interval = float(interval)
        box = adsb.box_for(terrain)
        self.source = MockSource.from_file(
            scenario_path, seed=seed, box=box, datum=datum, clock=self.clock,
            ownship=self.ownship,
            rid_record=os.path.join(out_dir, "remote_id.jsonl") if out_dir else None)
        self.source.open()
        self.picture = adsb.Picture(self.source, terrain, self.source.datum, box,
                                    interval=self.interval)
        self.snapshot = None if snapshot is False else SnapshotSink(snapshot)
        self.recorder = Recorder(os.path.join(out_dir, "traffic.jsonl"), self.source,
                                 {"scenario_file": os.path.basename(scenario_path)}) \
            if out_dir else None
        self.next = 0.0
        self.updates = 0
        self.failed = None
        self.began = time.monotonic()

    def describe(self):
        return "%s, seed %s" % (self.source.scenario_name, self.source.seed)

    def observe(self, north, east, down, sim_ns=None):
        """One position report from the drone. Called for every one; writes once a second."""
        if self.failed:
            return None
        try:
            if sim_ns is None:
                # A simulator that does not stamp its messages: the room's clock is all there is.
                sim_ns = int((time.monotonic() - self.began) * 1e9)
            t = self.clock.report_ns(sim_ns)
            self.ownship.report(north, east, down, t)
            if t + 1e-9 < self.next:
                return None
            self.next = (int((t + 1e-9) / self.interval) + 1) * self.interval
            payload = self.picture.update()
            if self.snapshot:
                self.snapshot.write(payload)
            if self.recorder:
                self.recorder.write(payload)
            self.updates += 1
            return payload
        except Exception as e:
            self.failed = "%s: %s" % (e.__class__.__name__, e)
            print("warning:  generated traffic stopped (%s); the flight carries on without it"
                  % self.failed, flush=True)
            return None

    def close(self):
        self.source.close()
        if self.recorder:
            self.recorder.close()
            self.recorder = None
