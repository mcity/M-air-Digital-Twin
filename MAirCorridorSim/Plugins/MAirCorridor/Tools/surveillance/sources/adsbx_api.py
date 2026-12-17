"""adsbx_api.py - live ADS-B from an API the user has chosen, in the ADSBx v2 format.

    Used by adsb.py (--source api, --api-url), the planner and the dispatcher's dashboard; not
    run on its own. The guide is SURVEILLANCE.md, "Live traffic from an ADS-B API".

WHAT THIS IS FOR. Several services answer the same question in the same format: "what is within
so many nautical miles of this point", as an ADS-B Exchange v2 message. airplanes.live is the one
the documentation uses as its example. This asks one of them, at the pace it allows, and hands
the answer to the parser every ADSBx v2 source shares (adsbx_v2.py).

NO ADDRESS IS BUILT IN. There is no default URL in this file or anywhere else in the project.
Whoever runs it writes the address of the provider THEY have chosen into a configuration file of
their own, and says in that file that they have read that provider's terms:

    {"adsb": {"api": {
        "provider_name": "airplanes.live",
        "url_template": "https://api.airplanes.live/v2/point/{lat}/{lon}/{radius_nm}",
        "accept_terms": true
    }}}

    provider_name      shown wherever the traffic is shown, and written into each track's "source"
    url_template       {lat}, {lon} and {radius_nm} are filled in
    accept_terms       must be true before anything is asked. Until then open() refuses and
                       says what is being agreed to
    poll_interval_s    seconds between requests (default 2)
    rate_limit_s       the provider's published least time between requests (default 1). An
                       interval shorter than this is raised to it, and said
    radius_nm          default: enough to cover the box being watched
    max_radius_nm      the provider's largest radius (default 250)
    lat, lon           the point asked about (default: the middle of the box)
    timeout_s          how long to wait for an answer (default 10)
    headers            for a provider that wants a key. Each value is "env:NAME" or
                       "file:/path", never the key itself, so the file can be shared

The file is found from --api-config, or the MAIRCORRIDOR_ADSB_API environment variable, or
adsb_api.json beside adsb.py. surveillance/adsb_api.sample.jsonc is a copy to start from.

OR BY LINK, FOR A RECEIVER OF YOUR OWN. from_url() takes the whole address, as --api-url does,
with no file. readsb answers in this same format, so your own receiver is asked exactly as a
provider is. A link is taken to be your own receiver, wherever it is: there is nobody's terms to
accept, it is asked every second, and after a failure it is tried again within fifteen seconds.
The exception is a link to a public service this knows by name (PUBLIC_SERVICES): that one's
terms have to be accepted as above. The list is a reminder, not a lock. Whoever runs this is
responsible for the link they give it.

PLAIN HTTP is taken for a receiver given by its link, and for this computer. A provider has to be
asked over https, because anyone on the way could read or change the answer, or read a key.

A RECEIVER THAT HAS FROZEN. Each position is dated by how old the message says it is, so a file
that has stopped being rewritten would look fresh for ever. The message carries its own time, and
when that has not moved for fifteen seconds the answer is treated as a failure.

WHEN THE PROVIDER SAYS NO. A free service owes nobody an answer, and may limit, refuse or stop.
So after a refusal this waits, and waits longer after each one in a row: twice as long each
time, up to five minutes, or as long as the provider's own Retry-After asks. "Too many requests"
(429), a server error (5xx), a timeout and an answer that is not ADSBx v2 are all treated this
way; "forbidden" (401, 403) starts at the five minutes, since that is a quota or a block and
asking again soon can only make it worse. Every one is a Report with no tracks and the reason,
so the health says "rate limited" or "no answer" and the last good picture is kept and aged.

WHAT IT NEVER DOES.
  - It never asks faster than the provider's published limit, and never asks during a wait,
    whoever calls poll() and however often.
  - It never tries a second key or a second address to get round a limit. There is one.
  - It never prints or records a header, and a key written into the address after a "?" is
    left out of everything shown.
  - It never records what it receives. A recording happens only when the user asks for one
    (--record), stays on this computer, and is marked with the provider's name. Data from a
    third-party API must not be put in the repository, a release or the dataset.
"""

import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import adsb                                                                         # noqa: E402
from surveillance.mock import geo                                                   # noqa: E402
from surveillance.source import Report, Source                                      # noqa: E402
from surveillance.sources import adsbx_v2                                           # noqa: E402

ENV = "MAIRCORRIDOR_ADSB_API"
DEFAULT_FILE = "adsb_api.json"
DEFAULT_INTERVAL_S = 2.0
DEFAULT_RATE_LIMIT_S = 1.0
DEFAULT_MAX_RADIUS_NM = 250.0
BACKOFF_FLOOR_S = 5.0
BACKOFF_CEILING_S = 300.0
RETRY_AFTER_CEILING_S = 3600.0
NM = 1852.0
USER_AGENT = "MAirCorridor-surveillance"
RECEIVER_NAME = "local ADS-B receiver"
RECEIVER_INTERVAL_S = 1.0
RECEIVER_CEILING_S = 15.0         # the longest wait after a failure, for a receiver of one's own
FROZEN_AFTER_S = 15.0
# Services with terms of their own, by domain: a link to one is not a receiver of one's own.
PUBLIC_SERVICES = ("airplanes.live", "adsb.lol", "adsb.fi", "adsb.one", "adsbexchange.com",
                   "rapidapi.com", "theairtraffic.com", "opensky-network.org",
                   "flightaware.com", "flightradar24.com")
KEYS = ("provider_name", "url_template", "accept_terms", "poll_interval_s", "rate_limit_s",
        "radius_nm", "max_radius_nm", "lat", "lon", "timeout_s", "headers")


class TermsNotAccepted(ValueError):
    """The configuration does not yet say the provider's terms have been accepted."""


def find_config(explicit=None):
    """The API configuration file: given, named by the environment, or beside adsb.py."""
    return explicit or os.environ.get(ENV) or os.path.join(adsb.HERE, DEFAULT_FILE)


def load_config(path):
    """The "adsb": {"api": {...}} part of a configuration file (comments allowed)."""
    from recording import load_jsonc
    if not os.path.isfile(path):
        raise ValueError(
            "there is no API configuration at %s. No provider is built in: copy "
            "surveillance/adsb_api.sample.jsonc to that name, put in the address of the "
            "provider you have chosen, and read SURVEILLANCE.md" % path)
    data = load_jsonc(path)
    if isinstance(data, dict) and isinstance(data.get("adsb"), dict):
        data = data["adsb"].get("api")
    if not isinstance(data, dict):
        raise ValueError("%s has no {\"adsb\": {\"api\": {...}}} in it" % path)
    unknown = sorted(set(data) - set(KEYS))
    if unknown:
        raise ValueError("%s: not a setting of adsb.api: %s" % (path, ", ".join(unknown)))
    return data


def shown(url):
    """An address as it may be printed: without anything after a "?", where a key can sit."""
    return url.split("?", 1)[0]


def is_public_service(host):
    """True for a service in PUBLIC_SERVICES, or any name under it."""
    host = (host or "").lower().rstrip(".")
    return any(host == name or host.endswith("." + name) for name in PUBLIC_SERVICES)


def host_of(url):
    """The host in an address. Raises ValueError when there is none, or a password is in it."""
    parts = urllib.parse.urlsplit(url)
    if parts.username is not None or parts.password is not None:
        raise ValueError("the address has a user name or password in it: take it out, nothing "
                         "secret goes there")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("not a web address: %s. It should begin http:// or https://"
                         % (shown(url) or "(blank)"))
    return parts.hostname


def fetch(url, headers, timeout):
    """(status, response headers, body) for one GET. The one place the network is touched."""
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.status, dict(answer.headers.items()), answer.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()) if e.headers else {}, b""


class AdsbxApiSource(Source):
    kind = "adsb-api"

    def __init__(self, config, box, interval=None, fetch=fetch, quiet=False, own=False):
        self.config = dict(config)
        self.box = tuple(box)
        self.fetch = fetch
        self.quiet = quiet
        self.own = bool(own)          # a receiver of the user's, not a third party's service
        self.ceiling = RECEIVER_CEILING_S if self.own else BACKOFF_CEILING_S
        self.warnings = []
        self.provider = str(config.get("provider_name") or "").strip()
        self.template = str(config.get("url_template") or "").strip()
        if not self.provider or not self.template:
            raise ValueError("adsb.api needs provider_name and url_template: no provider is "
                             "built in, so name the one you have chosen")
        self.accepted = config.get("accept_terms") is True
        self.name = self.provider
        self.timeout = float(config.get("timeout_s", 10.0))

        self.rate_limit = max(0.0, float(config.get("rate_limit_s", DEFAULT_RATE_LIMIT_S)))
        wanted = float(config.get("poll_interval_s", DEFAULT_INTERVAL_S)
                       if interval is None else interval)
        if wanted < self.rate_limit:
            self.warnings.append(
                "an interval of %.2f s is faster than %s's published limit of one request "
                "every %.2f s; using %.2f s" % (wanted, self.provider, self.rate_limit,
                                                self.rate_limit))
            wanted = self.rate_limit
        self.interval = max(0.05, wanted)

        west, south, east, north = self.box
        self.lat = float(config.get("lat", (south + north) / 2.0))
        self.lon = float(config.get("lon", (west + east) / 2.0))
        reach = max(geo.distance(self.lon, self.lat, x, y)
                    for x in (west, east) for y in (south, north)) / NM
        limit = float(config.get("max_radius_nm", DEFAULT_MAX_RADIUS_NM))
        radius = float(config.get("radius_nm", math.ceil(reach)))
        if radius > limit:
            self.warnings.append("a radius of %.0f NM is more than %s allows; using %.0f NM"
                                 % (radius, self.provider, limit))
            radius = limit
        if radius < reach - 1.0 and "{radius_nm}" in self.template:
            self.warnings.append("a radius of %.0f NM does not reach the corners of the box "
                                 "being watched (%.0f NM away)" % (radius, reach))
        self.radius = radius
        try:
            self.url = self.template.format(lat="%.4f" % self.lat, lon="%.4f" % self.lon,
                                            radius_nm="%d" % round(self.radius))
        except (KeyError, IndexError, ValueError) as e:
            raise ValueError("url_template may hold {lat}, {lon} and {radius_nm} and nothing "
                             "else in braces: %s" % e)
        host = host_of(self.url)
        if (not self.own and not self.url.lower().startswith("https://")
                and host not in ("localhost", "127.0.0.1", "::1")):
            raise ValueError("use https for %s, not plain http: anyone on the way could read or "
                             "change it. A receiver of your own can be given as --api-url" % host)
        self.header_spec = config.get("headers") or {}
        if not isinstance(self.header_spec, dict):
            raise ValueError("adsb.api.headers is an object of name: \"env:NAME\"")
        for key, value in self.header_spec.items():
            if not (isinstance(value, str) and value.startswith(("env:", "file:"))):
                raise ValueError("the header %s must be \"env:NAME\" or \"file:/path\", not "
                                 "the value itself: nothing secret goes in this file" % key)

        self.requests = 0             # how many were really made
        self.failures = 0             # in a row
        self.last_request = None
        self.not_before = None        # no request before this time
        self.last_error = None
        self.last_tracks = None
        self.last_server_time = None
        self.server_moved = None      # when the message's own time was last seen to change
        self.skipped = 0              # aircraft in the last answer that could not be read

    @classmethod
    def from_file(cls, path=None, **kw):
        return cls(load_config(find_config(path)), **kw)

    @classmethod
    def from_url(cls, url, box, accept_terms=False, **kw):
        """A source from its address alone, with no configuration file.

        It is taken to be the user's own receiver, unless it is a public service known by name:
        then accept_terms has to be said for it."""
        url = str(url or "").strip()
        host = host_of(url)
        config = {"url_template": url}
        own = not is_public_service(host)
        if own:
            config.update(provider_name=RECEIVER_NAME, accept_terms=True, rate_limit_s=0.0,
                          poll_interval_s=RECEIVER_INTERVAL_S, timeout_s=5.0)
        else:
            config.update(provider_name=host, accept_terms=bool(accept_terms))
        return cls(config, box, own=own, **kw)

    # ---- the terms ---------------------------------------------------------------------------
    def notice(self):
        """What the user is told, and is agreeing to, before anything is asked."""
        if self.own:
            return ("Live traffic from the %s\n    at %s\n    every %.1f s\n"
                    "Taken to be your own receiver. If it is somebody else's service, its terms "
                    "apply." % (self.provider, shown(self.url), self.interval))
        return ("Live traffic will be asked of %s\n"
                "    at %s\n"
                "    every %.1f s, for %.0f NM around %.4f, %.4f.\n"
                "This is a third party's service, and you are responsible for using it within "
                "its terms.\nRead them, and read them again now and then: they can change. "
                "What it sends may not be redistributed,\nso a recording of it stays on this "
                "computer."
                % (self.provider, shown(self.url), self.interval, self.radius, self.lat,
                   self.lon))

    def open(self):
        if not self.accepted:
            raise TermsNotAccepted(
                self.notice() + "\nNothing has been asked. To go on, set \"accept_terms\": true "
                "under adsb.api in your configuration file, or add --accept-terms to --api-url.")
        return self

    def describe(self):
        return {"source": self.name, "kind": self.kind, "synthetic": False,
                "provider": self.provider, "url": shown(self.url),
                "note": "real aircraft, from a link taken to be our own receiver" if self.own else
                        "received from a third-party API. Keep this file on this computer; "
                        "do not publish or redistribute it"}

    # ---- one poll ----------------------------------------------------------------------------
    def poll(self, now):
        self.open()                               # never a request without the terms accepted
        if self.not_before is not None and now < self.not_before:
            # Waiting after a refusal. Whoever is calling, nothing is asked until it is over.
            wait = self.not_before - now
            return Report(None, error="%s; asking again in %.0f s" % (self.last_error, wait),
                          wait=wait)
        if self.last_request is not None and now - self.last_request < self.rate_limit - 1e-6:
            # Asked sooner than the provider allows: the last answer stands, nothing is sent.
            wait = self.rate_limit - (now - self.last_request)
            if self.last_tracks is None:
                return Report(None, error=self.last_error or "waiting for the first answer",
                              wait=wait)
            return Report(list(self.last_tracks), server_time=self.last_server_time, wait=wait)

        self.last_request = now
        self.requests += 1
        try:
            status, headers, body = self.fetch(self.url, self._headers(), self.timeout)
        except Exception as e:                    # no answer at all: a timeout, no network
            reason = getattr(e, "reason", None) or e
            return self._refused(now, "no answer from %s (%s)"
                                 % (self.provider, str(reason) or e.__class__.__name__))
        if status == 429:
            return self._refused(now, "rate limited by %s (HTTP 429)" % self.provider, headers)
        if status in (401, 403):
            return self._refused(
                now, "refused by %s (HTTP %d): a quota used up, a key it does not accept, or "
                "this address blocked" % (self.provider, status), headers,
                at_least=BACKOFF_CEILING_S)
        if status >= 500:
            return self._refused(now, "%s is having trouble (HTTP %d)" % (self.provider, status),
                                 headers)
        if status != 200:
            return self._refused(now, "%s answered HTTP %d: check url_template"
                                 % (self.provider, status), headers, at_least=60.0)
        try:
            message = json.loads(body.decode("utf-8"))
            tracks, self.skipped = adsbx_v2.parse(message, now, self.provider)
            _rows, server_time = adsbx_v2.aircraft_list(message)
        except (ValueError, UnicodeDecodeError) as e:
            return self._refused(now, "%s did not answer in the ADSBx v2 format: %s"
                                 % (self.provider, e))
        if server_time is not None:
            if server_time != self.last_server_time or self.server_moved is None:
                self.server_moved = now
            elif now - self.server_moved > FROZEN_AFTER_S:
                return self._refused(
                    now, "%s is answering, but its data has not changed for %.0f s: the receiver "
                    "behind it may have stopped" % (self.provider, now - self.server_moved))
        west, south, east, north = self.box
        tracks = [t for t in tracks if west <= t.lon <= east and south <= t.lat <= north]
        self.failures = 0
        self.not_before = None
        self.last_error = None
        self.last_tracks = tracks
        self.last_server_time = server_time
        extra = {"provider": self.provider}
        if self.skipped:
            extra["aircraft_not_read"] = self.skipped
        return Report(tracks, server_time=server_time, extra=extra)

    def _headers(self):
        out = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        for key, value in self.header_spec.items():
            secret = adsb.resolve_secret(value)
            if secret is None:
                raise RuntimeError("the header %s is set from %s, which is empty or missing"
                                   % (key, value.split(":", 1)[0] + ":..."))
            out[key] = secret
        return out

    def _refused(self, now, why, headers=None, at_least=0.0):
        """Note a failure, work out how long to leave the provider alone, and report it."""
        self.failures += 1
        wait = min(self.ceiling,
                   max(BACKOFF_FLOOR_S, self.interval) * 2.0 ** min(self.failures - 1, 16))
        wait = max(wait, min(at_least, self.ceiling))
        asked = _retry_after(headers)
        if asked is not None:
            wait = max(wait, min(asked, RETRY_AFTER_CEILING_S))
        self.not_before = now + wait
        self.last_error = why
        return Report(None, error="%s; asking again in %.0f s" % (why, wait), wait=wait)


def _retry_after(headers):
    """The provider's own Retry-After, in seconds, when it gives one as a number."""
    for key, value in (headers or {}).items():
        if key.lower() == "retry-after":
            try:
                return max(0.0, float(value))
            except (TypeError, ValueError):
                return None
    return None
