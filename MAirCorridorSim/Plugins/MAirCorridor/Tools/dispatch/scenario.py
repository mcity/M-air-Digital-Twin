"""scenario.py - one delivery request and the conditions it is judged in.

    Used by the rest of the dispatch package and by fly_mission.py --conditions.

WHAT THIS IS FOR. A dispatcher's question has several parts: what has to go from where to where,
the rule for using a drone (the battery reserve), the vehicles, the wind, the roads, the traffic
overhead and the sensors watching it. A scenario file holds all of them, so a demonstration is
one file that can be read, changed and run again, and so the fast model, the dashboard and the
flight in the simulator all work from the same statement of the day.

FILES IT POINTS AT are named relative to the scenario file: the mission (the drone's route), the
road route, the traffic scenario and the observation nodes.

WHAT IT NEVER DOES. It holds no live data and fetches none. Every value is written in the file,
and the file says it is synthetic.
"""
import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from dispatch import FORMAT                                                        # noqa: E402

SCENARIOS = os.path.join(HERE, "scenarios")
DEFAULT_SCENARIO = os.path.join(SCENARIOS, "kidney_windy_day.json")

DEFAULT_POLICY = {"min_reserve_pct": 50.0}


class Scenario:
    """A scenario file, with its paths resolved. `data` is the plain dict, safe to copy."""

    def __init__(self, data, path=None):
        if not isinstance(data, dict):
            raise ValueError("a scenario is a JSON object")
        if data.get("format") != FORMAT:
            raise ValueError("this is not a dispatch scenario: \"format\" is %r, not \"%s\""
                             % (data.get("format"), FORMAT))
        for key in ("request", "mission", "drone", "ambulance", "wind", "road"):
            if key not in data:
                raise ValueError("the scenario has no \"%s\"" % key)
        self.data = data
        self.path = path
        self.base = os.path.dirname(os.path.abspath(path)) if path else SCENARIOS

    @classmethod
    def load(cls, path=None):
        from recording import load_jsonc
        path = path or DEFAULT_SCENARIO
        return cls(load_jsonc(path), path)

    def copy(self):
        return Scenario(copy.deepcopy(self.data), self.path)

    def resolve(self, name):
        """A file the scenario names, as a path."""
        if not name:
            return None
        return name if os.path.isabs(name) else os.path.normpath(os.path.join(self.base, name))

    # ---- the parts ---------------------------------------------------------------------------
    @property
    def name(self):
        return self.data.get("name", "scenario")

    @property
    def request(self):
        return self.data["request"]

    @property
    def policy(self):
        return dict(DEFAULT_POLICY, **(self.data.get("policy") or {}))

    @property
    def mission_path(self):
        return self.resolve(self.data["mission"])

    @property
    def traffic_path(self):
        return self.resolve(self.data.get("traffic"))

    @property
    def challenges(self):
        return list(self.data.get("challenges") or [])

    def mission(self):
        from flightplan import Mission
        return Mission.load(self.mission_path)

    def axis(self):
        """The straight line from origin to destination, as ((lon, lat), (lon, lat)). Places
        "along the route" in the wind and elsewhere are measured along it."""
        a, b = self.request["from"], self.request["to"]
        return (float(a["lon"]), float(a["lat"])), (float(b["lon"]), float(b["lat"]))

    def wind(self):
        from dispatch.wind import MockJoulesSource
        return MockJoulesSource(self.data["wind"], self.axis())

    def road(self):
        from dispatch.roads import RoadRoute
        road = self.data["road"]
        return RoadRoute.load(self.resolve(road["route"]), road.get("congestion") or [])

    def nodes(self):
        from dispatch.nodes import Network
        entry = self.data.get("nodes")
        if not entry:
            return Network([])
        return Network.load(self.resolve(entry), down=self.data.get("nodes_down") or [])
