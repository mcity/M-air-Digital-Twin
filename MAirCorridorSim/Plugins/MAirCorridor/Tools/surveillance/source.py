"""source.py - what a source of traffic has to be, which is very little.

    Used by every source and by adsb.Picture; not run on its own.

THE WHOLE INTERFACE. A source is opened once, polled as often as it asks to be, and closed. Each
poll hands back a Report. That is all adsb.Picture needs to keep a picture, age it, assess its
health and write it out, so a new source (an API, a receiver) is one small class and nothing
downstream changes.

THE ONE RULE. A source that could not get an answer says so: Report(None, error="why"). It never
returns an empty list to mean "I failed", because an empty list means "I looked, and the sky is
empty", and the planner will tell a pilot there is nothing in the way. (adsb.FeedHealth is the
other half of this.)

WHAT IT NEVER DOES. A source does not project, convert a datum or touch the landscape's frame.
It reports where things are in longitude, latitude and the altitude it was given, and says which
altitude that is. The frame is worked out once, in adsb.py.
"""


class Report:
    """The answer to one poll.

    tracks        a list of model.Track, or None when the source could not answer
    error         why not, in words a person can act on
    server_time   the source's own time for this answer, if it gives one
    credits_left  for a source with a budget
    sim_time      simulated seconds, for a source that runs on simulated time
    extra         a dict merged into the update as written (for example "replayed": True)
    wait          seconds before the next poll, when the source knows better than its interval
    done          True when there will be nothing more (a recording that has ended)"""

    __slots__ = ("tracks", "error", "server_time", "credits_left", "sim_time", "extra", "wait",
                 "done")

    def __init__(self, tracks, error=None, server_time=None, credits_left=None, sim_time=None,
                 extra=None, wait=None, done=False):
        self.tracks = tracks
        self.error = error
        self.server_time = server_time
        self.credits_left = credits_left
        self.sim_time = sim_time
        self.extra = extra
        self.wait = wait
        self.done = done


class Source:
    """The base every source builds on. The attributes are read by adsb.Picture and adsb.Feed."""

    name = "unnamed source"       # what people are shown, and "source" in each update
    kind = "unknown"              # the short word written into each track's "source"
    interval = 1.0                # seconds between polls unless a Report says otherwise
    synthetic = False             # True when nothing this source reports exists
    spends_credits = False        # True when each poll costs something that runs out
    clock = None                  # a clock.py clock; None means the computer's

    def open(self):
        """Get ready. May be called more than once. May raise, with a message worth showing."""
        return self

    def poll(self, now):
        """One Report, for the time `now` on this source's clock."""
        raise NotImplementedError

    def close(self):
        pass

    def describe(self):
        """What a record of this source should say about where it came from."""
        return {"source": self.name, "kind": self.kind, "synthetic": self.synthetic}
