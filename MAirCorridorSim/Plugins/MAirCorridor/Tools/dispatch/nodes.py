"""nodes.py - the corridor's observation nodes: what the team can see, and what it cannot.

    Used by advisor.py, challenges.py and the dashboard.

WHAT THIS IS FOR. The picture of the sky a dispatcher looks at is only as complete as the
sensors behind it. A drone broadcasting Remote ID two kilometres from the nearest working
receiver is in the air and not on the screen. This module holds the ground sensor sites, each
with how far it can sense each kind of thing, and answers two questions: which of these tracks
would the team actually see, and along which stretches of a route is nobody listening. Marking a
node as down and asking again shows the gap that opens.

A NODE SEES BY RANGE AND NOTHING ELSE. Each node has a range for each sense (Remote ID, ADS-B,
radar) and sees anything of that kind inside it. That is enough to show a coverage gap; it is
not a reception model.

THE NODES ARE A STAND-IN. data/observation_nodes.json is invented and says so.

WHAT IT NEVER DOES. No terrain or building shadowing, no signal strength, no probability of
detection, no altitude limit. It hides nothing by itself: it marks each track as observed or
not, and the caller chooses how to draw that.
"""
import io
import json

from surveillance.mock import geo

FORMAT = "maircorridor-observation-nodes/1"
SENSES = ("rid", "adsb", "radar")


def sense_of(track):
    """Which sense picks a track up: Remote ID for a drone broadcasting it, ADS-B otherwise."""
    kind = str(track.get("surveillance") or "")
    return "rid" if kind.startswith("rid") else "adsb"


class Network:
    def __init__(self, nodes, down=()):
        down = set(down or ())
        self.nodes = []
        for node in nodes:
            one = dict(node)
            one["ranges_m"] = {k: float(v) for k, v in (node.get("ranges_m") or {}).items()}
            one["up"] = node.get("id") not in down and node.get("status", "up") != "down"
            self.nodes.append(one)

    @classmethod
    def load(cls, path, down=()):
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("format") != FORMAT:
            raise ValueError("%s is not an observation node file" % path)
        return cls(data.get("nodes") or [], down)

    def as_dicts(self):
        return [dict(n) for n in self.nodes]

    def down(self):
        return [n for n in self.nodes if not n["up"]]

    def seen_by(self, lon, lat, sense, include_down=False):
        """The ids of the nodes that sense something of this kind at this place."""
        out = []
        for node in self.nodes:
            if not (node["up"] or include_down):
                continue
            reach = node["ranges_m"].get(sense)
            if reach and geo.distance(node["lon"], node["lat"], lon, lat) <= reach:
                out.append(node["id"])
        return out

    def observe(self, tracks):
        """Each track with "seen_by" and "observed" added. A track nobody sees is still returned:
        the simulation knows it is there even though the team would not."""
        out = []
        for track in tracks:
            if track.get("lon") is None or track.get("lat") is None:
                continue
            seen = self.seen_by(track["lon"], track["lat"], sense_of(track))
            out.append(dict(track, seen_by=seen, observed=bool(seen)))
        return out

    def gaps(self, points, sense="rid"):
        """Stretches of a path no working node covers: [{"from_km", "to_km", "points"}].

        `points` is [(lon, lat, ...)] close enough together (a few hundred metres) that a gap
        is not stepped over."""
        out, dist, current, previous = [], 0.0, None, None
        for point in points:
            if previous is not None:
                dist += geo.distance(previous[0], previous[1], point[0], point[1])
            previous = point
            if self.seen_by(point[0], point[1], sense):
                current = None
                continue
            if current is None:
                current = {"from_km": round(dist / 1000.0, 2), "to_km": round(dist / 1000.0, 2),
                           "sense": sense, "points": []}
                out.append(current)
            current["to_km"] = round(dist / 1000.0, 2)
            current["points"].append([point[0], point[1]])
        return [g for g in out if g["to_km"] > g["from_km"]]

    def lost_by_failures(self, points, sense="rid"):
        """The gaps that exist only because a node is down: gaps now, less gaps with all up."""
        if not self.down():
            return []
        whole = Network([dict(n, status="up") for n in self.nodes])
        return [g for g in self.gaps(points, sense)
                if not any(abs(g["from_km"] - w["from_km"]) < 0.01
                           and abs(g["to_km"] - w["to_km"]) < 0.01
                           for w in whole.gaps(points, sense))]
