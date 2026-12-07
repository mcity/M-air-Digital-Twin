"""combined.py - several sources, as one picture.

    Used by adsb.py (--source api,mock) and the planner; not run on its own.

WHAT THIS IS FOR. Live traffic is whatever happens to be flying; a test wants an intruder in a
known place as well. So a live feed and the generator have to be on screen together, and each
keeps its own pace: an API is asked every two seconds, the generator moves every second, and
OpenSky every twenty. This holds each source's last answer, asks each one only when it is due,
and hands the whole lot on as one source like any other.

ONE OF THEM FAILING IS NOT ALL OF THEM FAILING, AND IS NOT NOTHING. When the API is rate limited
the generated traffic carries on, the API's last aircraft stay (and age, and are forgotten in
the usual way), and the report says which source failed and why. adsb.Picture marks the picture
"degraded" for as long as that lasts, and each update carries "source_health": every source's
own state, so "healthy overall" can never hide a feed that has stopped.

TWO SOURCES, ONE AIRCRAFT. The level keys every aircraft on "icao24", so two tracks with the
same one would fight over a single model. When two sources report the same address the one with
the newer position is kept. Generated identifiers ("~f0...", "rid:SIM...") cannot collide with
a real one, so a generated aircraft is never dropped for a real one or the other way round.
Telling that two DIFFERENT identifiers are the same aircraft (a drone seen by Remote ID and by
a radar, say) is association, and is not done here.

TIME. A combined picture runs on the computer's clock, because a live feed does. The generator
is handed that clock like the rest, so alongside live traffic it keeps pace with the room and is
NOT repeatable to the byte. For a repeatable run, use the generator on its own.

WHAT IT NEVER DOES. It never asks a source before that source says it may be asked: a provider
that has said "wait five minutes" is left alone for five minutes while the others carry on.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import adsb                                                                         # noqa: E402
from surveillance.source import Report, Source                                      # noqa: E402


class _Member:
    __slots__ = ("source", "tracks", "due", "error", "done", "health", "report")

    def __init__(self, source, now):
        self.source = source
        self.tracks = None            # its last good answer
        self.due = None               # when it may next be asked
        self.error = None             # why its last attempt failed, or None
        self.done = False
        self.health = adsb.FeedHealth(getattr(source, "interval", 1.0), now)
        self.report = None


class CombinedSource(Source):
    kind = "combined"

    def __init__(self, sources):
        if not sources:
            raise ValueError("nothing to combine")
        self._now = 0.0
        self.started = False
        self.members = [_Member(s, lambda: self._now) for s in sources]
        self.name = " + ".join(getattr(s, "name", "unnamed") for s in sources)
        self.synthetic = any(getattr(s, "synthetic", False) for s in sources)
        self.spends_credits = any(getattr(s, "spends_credits", False) for s in sources)
        self.interval = min(float(getattr(s, "interval", 1.0)) for s in sources)
        self.clock = None             # the computer's: see TIME above

    @property
    def sources(self):
        return [m.source for m in self.members]

    def open(self):
        for member in self.members:
            member.source.open()
        return self

    def close(self):
        for member in self.members:
            member.source.close()

    def describe(self):
        return {"source": self.name, "kind": self.kind, "synthetic": self.synthetic,
                "sources": [m.source.describe() for m in self.members]}

    def poll(self, now):
        self._now = now
        if not self.started:
            # Health counts from the first poll, on whatever clock the caller keeps.
            self.started = True
            for member in self.members:
                member.health.started = now
        credits = sim_time = server_time = None
        extra = {}
        for member in self.members:
            if not member.done and (member.due is None or now >= member.due - 1e-6):
                self._ask(member, now)
            report = member.report
            if report is not None:
                if report.credits_left is not None:
                    credits = report.credits_left
                if report.sim_time is not None:
                    sim_time = report.sim_time
                if report.server_time is not None and member.error is None:
                    server_time = report.server_time
                if report.extra:
                    extra.update(report.extra)

        best = {}
        for member in self.members:
            for track in member.tracks or ():
                held = best.get(track.icao24)
                if held is None or _positioned(track) > _positioned(held):
                    best[track.icao24] = track
        extra["source_health"] = {
            getattr(m.source, "name", "unnamed"): m.health.assess(now=now) for m in self.members}

        errors = ["%s: %s" % (getattr(m.source, "name", "unnamed"), m.error)
                  for m in self.members if m.error]
        waits = [m.due - now for m in self.members if not m.done and m.due is not None]
        wait = max(0.05, min(waits)) if waits else None
        answered = [m for m in self.members if m.tracks is not None and m.error is None]
        if not answered:
            # Nobody has anything new to say. That is a failure, not an empty sky.
            return Report(None, error="; ".join(errors) or "no source has answered yet",
                          credits_left=credits, extra=extra, wait=wait,
                          done=all(m.done for m in self.members))
        return Report(list(best.values()), error="; ".join(errors) or None,
                      server_time=server_time, credits_left=credits, sim_time=sim_time,
                      extra=extra, wait=wait, done=all(m.done for m in self.members))

    def _ask(self, member, now):
        try:
            report = member.source.poll(now)
        except Exception as e:                    # one source must not take the others with it
            report = Report(None, error=str(e) or e.__class__.__name__)
        member.report = report
        member.done = bool(report.done)
        pace = float(getattr(member.source, "interval", 1.0))
        member.due = now + (pace if report.wait is None else max(0.0, report.wait))
        if report.tracks is None:
            if not member.done:
                member.error = report.error or "the request failed"
                member.health.failure(member.error)
        else:
            member.tracks = list(report.tracks)
            member.error = None
            member.health.success()


def _positioned(track):
    at = track.time_position if track.time_position is not None else track.last_contact
    return at if at is not None else float("-inf")
