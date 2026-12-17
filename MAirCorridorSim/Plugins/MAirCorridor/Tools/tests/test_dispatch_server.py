"""test_dispatch_server.py - the dashboard's server answers its page, without a browser or a simulator.

    py -3.10 tests/test_dispatch_server.py          (from Tools; pytest runs it too)

  the state        one answer holds everything the page draws, and says what is synthetic
  run              gives the windy-day verdict, and a later challenge marks it out of date
  challenges       are applied to the working scenario and cleared again by reset
  traffic          each aircraft says whether a working observation node sees it
  the flight       is started as fly_mission.py with the scenario's conditions and traffic (a
                   dry run here), its files are written, and the lines it prints are understood
  live aircraft    with a link, real aircraft are shown beside the generated ones and say so,
                   reach the advisor, survive a reset, and a slow receiver never holds up the page
  over HTTP        the page and the API are served on this machine, a request from another
                   site's page is refused, and a path cannot climb out of the web folder

Uses the real landscape plan, and is skipped without it.
"""
import io
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from surveillance_checks import Checks, adsbx_row, receiver_message                                      # noqa: E402

from flightplan import DEFAULT_PLAN                                         # noqa: E402


def ask(port, path, body=None, origin=None):
    request = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                     data=None if body is None else json.dumps(body).encode())
    if origin:
        request.add_header("Origin", origin)
    try:
        with urllib.request.urlopen(request, timeout=30) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read()


def run():
    if not os.path.isfile(DEFAULT_PLAN):
        print("skipped: no landscape plan at %s" % DEFAULT_PLAN)
        return 0
    import dispatch_server
    check = Checks()
    demo = dispatch_server.Demo()
    try:
        state = demo.state()
        check("one answer holds what the page draws",
              all(k in state for k in ("scenario", "route", "road", "nodes", "wind", "advisor",
                                       "catalog", "result", "flight"))
              and state["result"] is None and len(state["wind"]["profile"]) > 10)
        check("and says what is a stand-in",
              state["scenario"]["synthetic"] and state["wind"]["synthetic"]
              and state["road"]["synthetic"] and state["nodes"]["synthetic"])
        state = demo.run()
        check("run gives the windy-day verdict", state["result"]["verdict"]["vehicle"] == "ambulance"
              and any(f["id"] == "battery" for f in state["advisor"]),
              state["result"]["verdict"]["reason"])
        state = demo.challenge("node_down", {"ids": "N2"})
        check("a challenge marks the result out of date",
              state["result_stale"] and len(state["nodes"]["gaps"]) == 1
              and [c["type"] for c in state["scenario"]["challenges"]] == ["node_down"])
        state = demo.challenge("rogue_swarm", {"count": 4, "at_km": 6})
        deadline = time.time() + 30
        swarm = []
        while time.time() < deadline and len(swarm) < 4:
            time.sleep(1.0)
            swarm = [a for a in demo.traffic()["aircraft"]
                     if str((a.get("ids") or {}).get("uas_id", "")).startswith("SIMROGUE")]
        check("the swarm appears in the traffic", len(swarm) == 4, "%d drones" % len(swarm))
        check("and the failed node does not see it",
              bool(swarm) and not any(a["observed"] for a in swarm)
              and all(a["synthetic"] for a in swarm))
        state = demo.reset()
        check("reset clears the challenges", state["scenario"]["challenges"] == []
              and state["nodes"]["gaps"] == [])
        try:
            demo.challenge("meteor", {})
            check("an unknown challenge is refused", False)
        except ValueError:
            check("an unknown challenge is refused", True)

        # ---- the flight, as a dry run: no simulator --------------------------------------------
        demo.challenge("wind_stronger", {"scale": 1.1})
        demo.fly(time_scale=2, dry_run=True)
        argv = demo.flight.process.args
        deadline = time.time() + 120
        while demo.flight.running and time.time() < deadline:
            time.sleep(0.5)
        status = demo.flight.status()
        check("the flight is fly_mission.py with conditions and traffic",
              any(a.endswith("fly_mission.py") for a in argv) and "--conditions" in argv
              and "--traffic" in argv and "--stop-on-stdin" in argv
              and argv[argv.index("--time-scale") + 1] == "2", " ".join(argv[2:])[:100])
        check("the dry run finishes cleanly", status["exit_code"] == 0, status["log"][-3:])
        conditions = json.load(io.open(os.path.join(dispatch_server.RUN_DIR, "conditions.json"),
                                       encoding="utf-8"))
        traffic = json.load(io.open(os.path.join(dispatch_server.RUN_DIR, "traffic.json"),
                                    encoding="utf-8"))
        check("its conditions carry the challenge, with whole paths",
              abs(conditions["wind"]["surface"]["speed_ms"] - 8.25) < 0.01
              and os.path.isabs(conditions["mission"]) and os.path.isfile(conditions["mission"])
              and os.path.isfile(conditions["road"]["route"]))
        check("its traffic has the ambulance on the road",
              any(a["type"] == "ground_vehicle" and a["callsign"] == "SIMAMB1"
                  for a in traffic["aircraft"]))

        flight = dispatch_server.Flight(demo.terrain)
        flight._line('TRACK {"t": 1.0, "north": 22939.3, "east": 17869.2, "down": -80.8, '
                     '"deviation": 0.5, "conformance": {"text": "inside"}}')
        flight._line('ENERGY {"t": 12.0, "battery_pct": 97.5, "headwind_ms": 12.1, '
                     '"airspeed_ms": 31.6, "ground_ms": 19.5, "power_w": 3500.0, "wind_ms": 12.2, '
                     '"wind_from_deg": 288.0, "agl_m": 100.0}')
        flight._line('STATE {"from": "Accepted", "to": "Activated", "reason": "departing"}')
        flight._line('ENERGY_END {"battery_end_pct": 15.2, "energy_wh": 920.0, "flown_s": 900.0, '
                     '"min_reserve_pct": 50.0, "meets_reserve": false}')
        status = flight.status()
        check("the lines a flight prints are understood",
              abs(status["track"][0][0] + 83.535) < 0.001 and abs(status["track"][0][1] - 42.2415) < 0.001
              and status["latest"]["battery_pct"] == 97.5 and status["state"]["to"] == "Activated"
              and status["end"]["meets_reserve"] is False, status["latest"])

        # ---- over HTTP -------------------------------------------------------------------------
        dispatch_server.Handler.demo = demo
        server = dispatch_server.ThreadingHTTPServer(("127.0.0.1", 0), dispatch_server.Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            code, kind, body = ask(port, "/")
            check("the page is served", code == 200 and "html" in kind and b"Dispatch" in body)
            code, kind, body = ask(port, "/api/state")
            check("and the state", code == 200 and json.loads(body)["scenario"]["name"])
            code, kind, body = ask(port, "/api/run", {})
            check("a run can be asked for", code == 200 and json.loads(body)["result"])
            code, kind, body = ask(port, "/api/challenge", {"type": "meteor"})
            check("a bad request is a 400 with a reason", code == 400 and b"not a challenge" in body)
            code, kind, body = ask(port, "/api/reset", {}, origin="http://example.invalid")
            check("another site's page is refused", code == 403, body[:60])
            code, kind, body = ask(port, "/..%2f..%2fdispatch_server.py")
            check("a path cannot leave the web folder", code == 404)
            check("it listens on this machine only", server.server_address[0] == "127.0.0.1")
        finally:
            server.shutdown()
            server.server_close()
    finally:
        demo.stopping.set()
        demo.flight.stop()
    live_aircraft(check, dispatch_server, demo)
    return check.done()


def live_aircraft(check, dispatch_server, plain):
    """The same server with a receiver's link: a stand-in on this machine, every aircraft invented."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    check("with no link nothing is live", plain.live is None and plain.traffic()["live"] is None)
    route = plain.scenario.mission().waypoints
    mid = route[len(route) // 2]
    slow = threading.Event()

    class Receiver(BaseHTTPRequestHandler):
        def do_GET(self):
            if slow.is_set():
                time.sleep(4.0)
            # One low over the route, one parked beside it.
            rows = [adsbx_row("a00001", mid.lon, mid.lat, alt_baro=1000, alt_geom=1000, gs=0.0),
                    adsbx_row("a00002", mid.lon, mid.lat, alt_baro="ground", alt_geom=700, gs=0.0)]
            body = json.dumps(receiver_message(time.time(), rows)).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    demo = dispatch_server.Demo(api_url="http://127.0.0.1:%d/aircraft.json" % server.server_port)
    try:
        def wait_for_both():
            deadline = time.time() + 30
            while time.time() < deadline:
                got = demo.traffic()
                real = [a for a in got["aircraft"] if a["live"]]
                if len(real) == 2 and len(got["aircraft"]) > 2:
                    break
                time.sleep(0.5)
            return got, real
        got, real = wait_for_both()
        check("live aircraft are beside the generated ones", len(real) == 2
              and len(got["aircraft"]) > 2, len(got["aircraft"]))
        check("each says which it is", all(not a["synthetic"] and a["observed"] for a in real)
              and all(a["synthetic"] for a in got["aircraft"] if not a["live"]))
        check("the live feed has its own health", got["live"]["health"]["state"] == "healthy"
              and got["live"]["source"] == "local ADS-B receiver", got["live"])
        found = {f["id"]: f for f in demo.state()["advisor"]}
        check("the advisor is told of the one in the air and not the parked one",
              "traffic_a00001" in found and "live ADS-B" in found["traffic_a00001"]["text"]
              and "traffic_a00002" not in found, sorted(found))
        feed = demo.live
        demo.reset()
        check("reset leaves the live feed running", demo.live is feed and feed.running
              and len(wait_for_both()[1]) == 2)
        slow.set()
        time.sleep(1.5)
        began = time.time()
        demo.traffic()
        took = time.time() - began
        check("a slow receiver does not hold up the page", took < 1.0, "%.2f s" % took)
        try:
            dispatch_server.Demo(api_url="https://api.airplanes.live/data")
            check("a public service needs its terms", False)
        except ValueError as e:
            check("a public service needs its terms", "--accept-terms" in str(e))
    finally:
        demo.stopping.set()
        demo.live.stop()
        server.shutdown()
        server.server_close()


def test_dispatch_server():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
