"""test_surveillance_api.py - the ADS-B API source asks politely, and says when it is refused.

    py -3.10 tests/test_surveillance_api.py          (from Tools; pytest runs it too)

No request in this test leaves the computer: the provider is a stand-in function, and for the
last part a small server on 127.0.0.1. Every aircraft is invented. It checks:

  nothing built in     no provider, no address: the configuration has to name one
  the terms            nothing is asked until accept_terms is true, and the refusal says what
                       is being agreed to
  no secrets           a header value must be "env:NAME" or "file:..."; what it resolves to is
                       sent, and never shown or recorded; a key after "?" is never shown
  the pace             an interval faster than the published limit is raised to it; a radius
                       beyond the provider's is cut to it; a poll made too soon asks nothing
  refusals             429, 5xx, a timeout and a wrong answer back off, doubling to a ceiling;
                       Retry-After is obeyed; 403 waits five minutes; nothing is asked while
                       waiting; a good answer clears it all
  health               a refusal is "degraded" with the reason, then "stale", never an empty
                       sky; the last good aircraft are kept
  by its link          a link is the user's own receiver: no terms, every second, a short wait
                       after a failure; a public service known by name still needs its terms,
                       and https; a frozen receiver is a failure
  the real thing       the same over HTTP to a server on this computer, and adsb.py --source api
                       from the command line (that part needs the landscape plan)
"""
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from surveillance_checks import (BOX, TOOLS, Checks, FakeProvider, FlatTerrain,      # noqa: E402
                                 adsbx_message, adsbx_row, receiver_message)

import adsb                                                                  # noqa: E402
from surveillance.clock import ManualClock                                   # noqa: E402
from surveillance.sources import adsbx_api                                   # noqa: E402
from surveillance.sources.adsbx_api import AdsbxApiSource, TermsNotAccepted  # noqa: E402

NOW = 1_800_000_000.0
# An address that cannot exist: ".invalid" is reserved for exactly this.
CONFIG = {"provider_name": "example provider",
          "url_template": "https://api.example.invalid/v2/point/{lat}/{lon}/{radius_nm}",
          "accept_terms": True}
ROWS = [adsbx_row("a00001", -83.70, 42.30), adsbx_row("a00002", -83.60, 42.25),
        adsbx_row("a00003", -80.00, 42.25)]                # the last is outside the box


def refuses(config, **kw):
    try:
        AdsbxApiSource(config, BOX, **kw)
    except ValueError as e:
        return str(e)
    return None


def run():
    check = Checks()

    # ---- nothing built in, and the terms -----------------------------------------------------
    check("with no provider named, it refuses", refuses({"accept_terms": True}) is not None)
    source_text = io.open(adsbx_api.__file__, encoding="utf-8").read().split('"""', 2)[2]
    found = re.findall(r"https?://[\w\[]", source_text)
    check("no address is built into the code", found == [], found)
    sample = adsbx_api.load_config(os.path.join(TOOLS, "surveillance", "adsb_api.sample.jsonc"))
    check("the sample switches nothing on",
          "url_template" not in sample and "accept_terms" not in sample, sorted(sample))

    provider = FakeProvider(ROWS)
    unaccepted = AdsbxApiSource(dict(CONFIG, accept_terms=False), BOX, fetch=provider)
    for label, call in (("open", unaccepted.open), ("poll", lambda: unaccepted.poll(NOW))):
        try:
            call()
            said = None
        except TermsNotAccepted as e:
            said = str(e)
        check("%s refuses until the terms are accepted" % label,
              said is not None and "example provider" in said and "accept_terms" in said
              and "api.example.invalid" in said, said)
    check("and nothing was asked of the provider", provider.calls == [])
    check("\"yes\" is not true", AdsbxApiSource(dict(CONFIG, accept_terms="yes"), BOX
                                               ).accepted is False)

    # ---- no secrets --------------------------------------------------------------------------
    said = refuses(dict(CONFIG, headers={"api-auth": "not-a-real-key-123"}))
    check("a key written in the file is refused", said is not None
          and "not-a-real-key-123" not in said, said)
    check("plain http to another computer is refused",
          refuses(dict(CONFIG, url_template="http://api.example.invalid/{lat}/{lon}")) is not None)
    check("something else in braces is refused",
          refuses(dict(CONFIG, url_template="https://api.example.invalid/{key}")) is not None)
    os.environ["MAIR_TEST_API_KEY"] = "made-up-for-this-test"
    keyed = AdsbxApiSource(
        dict(CONFIG, headers={"api-auth": "env:MAIR_TEST_API_KEY"},
             url_template=CONFIG["url_template"] + "?key=also-made-up"), BOX, fetch=provider)
    provider.now = NOW
    report = keyed.poll(NOW)
    url, headers = provider.calls[-1]
    check("the key is sent, from the environment", headers.get("api-auth") == "made-up-for-this-test")
    check("the address is filled in", "/42.3100/-83.4150/" in url and url.endswith("also-made-up"),
          url)
    shown = json.dumps(keyed.describe()) + keyed.notice() + repr(report.extra)
    check("neither key is shown or recorded",
          "made-up-for-this-test" not in shown and "also-made-up" not in shown)
    check("it does not say who is asking", "User-Agent" in headers
          and "@" not in headers["User-Agent"], headers.get("User-Agent"))
    del os.environ["MAIR_TEST_API_KEY"]
    report = AdsbxApiSource(dict(CONFIG, headers={"api-auth": "env:MAIR_TEST_API_KEY"}), BOX,
                            fetch=provider).poll(NOW)
    check("a key that is missing is a failure that says so",
          report.tracks is None and "api-auth" in report.error, report.error)

    # ---- the pace ----------------------------------------------------------------------------
    fast = AdsbxApiSource(dict(CONFIG, poll_interval_s=0.2), BOX)
    check("faster than the published limit is raised to it, and said",
          fast.interval == 1.0 and len(fast.warnings) == 1, fast.warnings)
    check("the default is every two seconds", AdsbxApiSource(CONFIG, BOX).interval == 2.0)
    wide = AdsbxApiSource(dict(CONFIG, radius_nm=400), BOX)
    check("a radius beyond the provider's is cut to it", wide.radius == 250.0, wide.warnings)
    usual = AdsbxApiSource(CONFIG, BOX)
    check("the radius covers the box by default", 35 <= usual.radius <= 60, usual.radius)

    provider = FakeProvider(ROWS)
    source = AdsbxApiSource(CONFIG, BOX, fetch=provider)
    provider.now = NOW
    report = source.poll(NOW)
    check("a good answer is tracks, inside the box only",
          sorted(t.icao24 for t in report.tracks) == ["a00001", "a00002"],
          [t.icao24 for t in report.tracks or []])
    check("each track carries the provider's name",
          all(t.source == "example provider" for t in report.tracks))
    again = source.poll(NOW + 0.3)
    check("asked again too soon, it asks nothing and the answer stands",
          len(provider.calls) == 1 and len(again.tracks) == 2 and 0.6 < again.wait < 0.8,
          (len(provider.calls), again.wait))

    # ---- refusals ----------------------------------------------------------------------------
    provider = FakeProvider(ROWS, script=[200, 429, 429, 429, 429, 429, 429, 429, 429, 200])
    source = AdsbxApiSource(CONFIG, BOX, fetch=provider)
    t = NOW
    provider.now = t
    source.poll(t)
    waits = []
    for _ in range(8):
        t += 2.0 if not waits else waits[-1]
        provider.now = t
        report = source.poll(t)
        waits.append(report.wait)
    check("429 backs off, doubling to five minutes",
          waits == [5.0, 10.0, 20.0, 40.0, 80.0, 160.0, 300.0, 300.0], waits)
    check("and the reason is said", report.tracks is None and "rate limited" in report.error
          and "429" in report.error, report.error)
    asked = len(provider.calls)
    inside = source.poll(t + 100.0)
    check("nothing is asked during the wait",
          len(provider.calls) == asked and inside.tracks is None and 199 < inside.wait < 201,
          (len(provider.calls) - asked, inside.wait))
    t += 300.0
    provider.now = t
    report = source.poll(t)
    check("a good answer clears it", report.tracks is not None and source.failures == 0
          and report.wait is None)

    def one(step, config=CONFIG, rows=ROWS):
        fake = FakeProvider(rows, script=[step])
        src = AdsbxApiSource(config, BOX, fetch=fake)
        return src.poll(NOW)

    report = one((429, {"Retry-After": "120"}))
    check("Retry-After is obeyed", report.wait == 120.0, report.wait)
    report = one((429, {"retry-after": "999999"}))
    check("but not for ever", report.wait == 3600.0, report.wait)
    report = one(403)
    check("403 waits five minutes and says what it may be",
          report.wait == 300.0 and "quota" in report.error, report.error)
    report = one(503)
    check("a server error backs off", report.tracks is None and report.wait == 5.0
          and "503" in report.error, report.error)
    report = one(404)
    check("404 points at the address", report.wait == 60.0 and "url_template" in report.error)
    report = one(socket.timeout("timed out"))
    check("a timeout is no answer, not no aircraft",
          report.tracks is None and "no answer" in report.error, report.error)
    report = one(200, rows=b"<html>busy</html>")
    check("an answer that is not JSON is a failure", report.tracks is None
          and "ADSBx v2" in report.error, report.error)
    report = one(200, rows=json.dumps({"msg": "quota exceeded"}).encode())
    check("an error message is a failure, with its words",
          report.tracks is None and "quota exceeded" in report.error, report.error)
    report = one(200, rows=[])
    check("an empty sky is an empty sky", report.tracks == [] and report.error is None)

    # ---- health, through the same Picture everything uses -------------------------------------
    provider = FakeProvider(ROWS, script=[200] + [429] * 40)
    source = AdsbxApiSource(CONFIG, BOX, fetch=provider)
    clock = ManualClock(NOW)
    source.clock = clock
    clock.kind = "wall"
    picture = adsb.Picture(source, FlatTerrain(), adsb.Datum(offset=34.0), BOX)
    provider.now = clock.now()
    payload = picture.update()
    check("healthy while it answers", payload["health"]["state"] == "healthy"
          and len(payload["aircraft"]) == 2 and payload["provider"] == "example provider",
          payload["health"])
    clock.advance(2.0)
    payload = picture.update()
    health = payload["health"]
    check("rate limited is degraded, and says so",
          health["state"] == "degraded" and "rate limited" in health["reason"]
          and health["trust_an_empty_sky"] is False, health)
    check("the last good aircraft are kept, and aged",
          len(payload["aircraft"]) == 2 and payload["aircraft"][0]["age_s"] >= 3.0,
          [a["age_s"] for a in payload["aircraft"]])
    check("the loop is told how long to wait", picture.wait == 5.0, picture.wait)
    while clock.now() < NOW + 100.0:
        clock.advance(picture.wait or 2.0)
        payload = picture.update()
    check("an outage that goes on is stale", payload["health"]["state"] == "stale",
          payload["health"])
    while clock.now() < NOW + 400.0:
        clock.advance(picture.wait or 2.0)
        payload = picture.update()
    check("and the aircraft are forgotten, not flown on", payload["aircraft"] == []
          and payload["health"]["trust_an_empty_sky"] is False, payload["health"])
    never = AdsbxApiSource(CONFIG, BOX, fetch=FakeProvider(script=[503] * 9))
    never.clock = clock
    picture = adsb.Picture(never, FlatTerrain(), adsb.Datum(offset=34.0), BOX)
    for _ in range(4):
        payload = picture.update()
        clock.advance(picture.wait)
    check("a provider that never answers is down",
          payload["health"]["state"] == "down" and "503" in payload["health"]["reason"],
          payload["health"])

    # ---- by its link ---------------------------------------------------------------------------
    services = [h for h in ("api.airplanes.live", "AIRPLANES.LIVE", "api.adsb.lol.", "10.0.0.1",
                            "141.0.0.1", "notadsb.lol", "adsb.lol.example", "localhost", "")
                if adsbx_api.is_public_service(h)]
    check("what counts as a public service",
          services == ["api.airplanes.live", "AIRPLANES.LIVE", "api.adsb.lol."], services)

    link = "http://192.168.1.5:8080/re-api/?circle=42.3,-83.7,60"
    state = {"now": NOW, "status": 200}

    def receiver(url, headers, timeout):
        state["url"] = url
        return state["status"], {}, json.dumps(receiver_message(state["now"], ROWS)).encode()

    own = AdsbxApiSource.from_url(link, BOX, fetch=receiver)
    report = own.open().poll(NOW)
    check("a receiver is asked by its link, as given, with no terms",
          state["url"] == link and own.interval == 1.0 and own.warnings == []
          and len(report.tracks) == 2 and report.server_time == NOW,
          (state.get("url"), own.warnings, report.error))
    check("and is not called a third party",
          "third" not in own.notice() + json.dumps(own.describe()), own.describe())
    for step in range(1, 15):
        report = own.poll(NOW + step)
    check("a time that has not moved for a moment is let be", report.error is None)
    report = own.poll(NOW + 17)
    check("a receiver that has frozen is a failure",
          report.tracks is None and "not changed" in report.error, report.error)
    state["now"] = NOW + 30
    report = own.poll(NOW + 30)
    check("and good again when it moves", report.error is None and len(report.tracks) == 2)
    state["status"], t, waits = 503, NOW + 31, []
    for _ in range(4):
        report = own.poll(t)
        waits.append(report.wait)
        t += report.wait
    check("a receiver of one's own is tried again soon", waits == [5.0, 10.0, 15.0, 15.0],
          waits)

    def by_link(url, **kw):
        try:
            return AdsbxApiSource.from_url(url, BOX, fetch=receiver, **kw).open()
        except ValueError as e:
            return str(e)
    for mine in ("http://public.example/data", "https://8.8.8.8:8042/"):
        got = by_link(mine)
        check("a public address is taken as a receiver: %s" % mine,
              isinstance(got, AdsbxApiSource) and got.own, got)
    said = by_link("https://api.airplanes.live/data")
    check("a public service needs its terms", isinstance(said, str)
          and "--accept-terms" in said and "api.airplanes.live" in said, said)
    far = by_link("https://api.airplanes.live/data", accept_terms=True)
    check("with them it is used, as a third party's", isinstance(far, AdsbxApiSource)
          and not far.own and far.interval == 2.0 and "third-party" in json.dumps(far.describe()))
    said = by_link("http://api.airplanes.live/data", accept_terms=True)
    check("but not over plain http", isinstance(said, str) and "https" in said, said)
    for bad in ("", "receiver.example/data", "ftp://10.0.0.1/x", "http://me:pw@10.0.0.1/x",
                "http://localhost@public.example/x"):
        said = by_link(bad)
        check("refused: %r" % bad, isinstance(said, str) and "pw" not in said.replace(
            "password", ""), said)

    # ---- over real HTTP, to this computer only ------------------------------------------------
    script = [200, 429, 200, 200, 200, 200]
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            import time
            seen.append((self.path, self.headers.get("User-Agent")))
            status = script.pop(0) if script else 200
            body = json.dumps(adsbx_message(time.time(), ROWS)).encode() if status == 200 else b""
            self.send_response(status)
            if status == 429:
                self.send_header("Retry-After", "7")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    local = dict(CONFIG, url_template="http://127.0.0.1:%d/v2/point/{lat}/{lon}/{radius_nm}"
                 % server.server_port, rate_limit_s=0)
    folder = tempfile.mkdtemp(prefix="api_")
    try:
        import time
        source = AdsbxApiSource(local, BOX)
        t = time.time()
        report = source.poll(t)
        check("a real request to this computer is answered",
              report.tracks is not None and len(report.tracks) == 2
              and seen[0][0].startswith("/v2/point/42.3100/-83.4150/"), seen[:1])
        check("the answer's own time comes back", abs((report.server_time or 0) - t) < 5.0)
        report = source.poll(t + 2.0)
        check("a real 429 with Retry-After is obeyed",
              report.tracks is None and report.wait == 7.0, (report.error, report.wait))

        from flightplan import DEFAULT_PLAN
        if not os.path.isfile(DEFAULT_PLAN):
            print("%-56s %s" % ("the command line", "skipped: no landscape plan at %s"
                                % DEFAULT_PLAN))
        else:
            def command(config, *more):
                path = os.path.join(folder, "adsb_api.json")
                with io.open(path, "w", encoding="utf-8") as f:
                    json.dump({"adsb": {"api": config}}, f)
                env = dict(os.environ, PYTHONUNBUFFERED="1")
                env.pop(adsbx_api.ENV, None)
                return subprocess.run(
                    [sys.executable, os.path.join(TOOLS, "adsb.py"), "--source", "api",
                     "--api-config", path, "--altitude-offset", "34"] + list(more),
                    capture_output=True, text=True, timeout=120, env=env)

            # By link, with nothing in a file, into the file the level reads.
            level = os.path.join(folder, "maircorridor_traffic.json")
            done = subprocess.run(
                [sys.executable, os.path.join(TOOLS, "adsb.py"), "--once", "--altitude-offset",
                 "34", "--snapshot", "--api-url",
                 "http://127.0.0.1:%d/data/aircraft.json" % server.server_port],
                capture_output=True, text=True, timeout=120,
                env=dict(os.environ, PYTHONUNBUFFERED="1", TMPDIR=folder, TEMP=folder, TMP=folder))
            written = json.load(io.open(level, encoding="utf-8")) if os.path.isfile(level) else {}
            check("--api-url alone is enough, and --snapshot alone is the level's file",
                  done.returncode == 0 and "TEST01" in done.stdout
                  and written.get("source") == adsbx_api.RECEIVER_NAME
                  and len(written.get("aircraft", [])) == 2 and not written["synthetic"]
                  and "accepted" not in done.stdout, (done.stdout[-300:], done.stderr[-300:]))

            before = len(seen)
            done = command(dict(local, accept_terms=False), "--once")
            check("the command line stops at the terms",
                  done.returncode != 0 and "accept_terms" in done.stderr
                  and "example provider" in done.stderr and len(seen) == before,
                  done.stderr[-200:])
            done = command(local, "--once")
            check("with them accepted it shows the notice and the traffic",
                  done.returncode == 0 and "example provider" in done.stdout
                  and "responsible" in done.stdout and "TEST01" in done.stdout,
                  (done.stdout[-200:], done.stderr[-200:]))
            record = os.path.join(folder, "kept.jsonl")
            scenario = os.path.join(TOOLS, "surveillance", "scenarios", "mcity_drones_rid.json")
            done = subprocess.run(
                [sys.executable, os.path.join(TOOLS, "adsb.py"), "--source", "api,mock",
                 "--scenario", scenario, "--api-config", os.path.join(folder, "adsb_api.json"),
                 "--altitude-offset", "34", "--once", "--quiet", "--record", record],
                capture_output=True, text=True, timeout=120,
                env=dict(os.environ, PYTHONUNBUFFERED="1"))
            payload = json.loads(done.stdout.split("TRAFFIC ", 1)[1]) if "TRAFFIC " in \
                done.stdout else {}
            kinds = sorted({a["source"] for a in payload.get("aircraft", [])})
            check("api,mock shows live and generated traffic together",
                  kinds == ["example provider", "mock"] and payload.get("synthetic") is True,
                  (kinds, done.stderr[-200:]))
            header = json.loads(io.open(record, encoding="utf-8").readline())
            check("a recording says whose data it holds",
                  "example provider" in json.dumps(header) and "redistribute" in
                  json.dumps(header), header)
    finally:
        server.shutdown()
        shutil.rmtree(folder, ignore_errors=True)
    return check.done()


def test_adsb_api_source():
    assert run() == 0


if __name__ == "__main__":
    sys.exit(1 if run() else 0)
