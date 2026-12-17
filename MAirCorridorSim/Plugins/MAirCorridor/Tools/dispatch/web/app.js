// The dispatcher dashboard's page. It draws what dispatch_server.py hands it and decides
// nothing itself: the models, the advisor and the verdict are all worked out by the server.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const mmss = (s) => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
const minutes = (s) => Math.floor(s / 60) + " min " + String(Math.round(s % 60) % 60).padStart(2, "0") + " s";

const LEVEL = {                       // road congestion: a status, so colour plus a word
  clear: { color: "#0aac23", word: "clear" }, moderate: { color: "#fbb315", word: "moderate" },
  heavy: { color: "#f18a59", word: "heavy" }, stopped: { color: "#dc3c3d", word: "stopped" } };
const SEVERITY = { warning: { icon: "!", word: "Warning" }, caution: { icon: "▲", word: "Caution" },
                   info: { icon: "i", word: "Note" } };

let state = null;
let traffic = { aircraft: [] };
const show = { road: true, live: true, adsb: true, rid: true, nodes: true, route: true };
const LIVE = "#c2186b";               // real aircraft, so never the generated ones' black
const play = { on: false, t: 0, last: 0 };

// ---- the map ---------------------------------------------------------------------------------
const map = L.map("map", { zoomControl: true, preferCanvas: true }).setView([42.262, -83.63], 12);
L.tileLayer("/tiles/{z}/{x}/{y}.png", { maxZoom: 18,
  attribution: "&copy; OpenStreetMap contributors" }).addTo(map);
const layer = {};
for (const name of ["road", "nodes", "gaps", "jammers", "route", "flown", "traffic", "vehicles"]) {
  layer[name] = L.layerGroup().addTo(map);
}
let fitted = false;

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}

function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, 6000);
}

function tip(evt, html) {
  const el = $("tip");
  if (!html) { el.hidden = true; return; }
  el.innerHTML = html;
  el.hidden = false;
  el.style.left = Math.min(window.innerWidth - el.offsetWidth - 8, evt.clientX + 12) + "px";
  el.style.top = (evt.clientY + 14) + "px";
}

// ---- static layers: redrawn when the scenario changes -----------------------------------------
function drawStatic() {
  const s = state;
  layer.road.clearLayers(); layer.nodes.clearLayers(); layer.gaps.clearLayers();
  layer.jammers.clearLayers(); layer.route.clearLayers();

  if (show.road) {
    for (const run of s.road.runs) {
      const lv = LEVEL[run.level] || LEVEL.clear;
      L.polyline(run.points.map((p) => [p[1], p[0]]), { color: "#ffffff", weight: 8, opacity: 0.9 }).addTo(layer.road);
      L.polyline(run.points.map((p) => [p[1], p[0]]), { color: lv.color, weight: 5, opacity: 0.95 })
        .bindTooltip(esc(run.road || "road") + ": " + lv.word + " traffic" + (run.note ? " (" + esc(run.note) + ")" : "") +
                     ", " + Math.round(run.factor * 100) + "% of free flow", { sticky: true })
        .addTo(layer.road);
    }
  }
  if (show.nodes) {
    for (const n of s.nodes.list) {
      const color = n.up ? "#6a4ce2" : "#666666";
      L.circle([n.lat, n.lon], { radius: n.ranges_m.rid || 0, color, weight: 1, dashArray: n.up ? null : "4 4",
        fillColor: color, fillOpacity: n.up ? 0.06 : 0.0, interactive: false }).addTo(layer.nodes);
      L.circleMarker([n.lat, n.lon], { radius: 6, color: "#ffffff", weight: 2, fillColor: color, fillOpacity: 1 })
        .bindTooltip(esc(n.id + " " + n.name) + (n.up ? "" : " (DOWN)"),
                     { permanent: true, direction: "top", className: "node-tip", offset: [0, -6] })
        .addTo(layer.nodes);
    }
    for (const g of s.nodes.gaps) {
      L.polyline(g.points.map((p) => [p[1], p[0]]), { color: "#dc3c3d", weight: 9, opacity: 0.45 })
        .bindTooltip("No Remote ID coverage, km " + g.from_km + " to " + g.to_km, { sticky: true })
        .addTo(layer.gaps);
    }
  }
  for (const j of s.jammers) {
    L.circle([j.lat, j.lon], { radius: j.radius_m, color: "#191919", weight: 2, dashArray: "6 6",
      fillColor: "#191919", fillOpacity: 0.12 })
      .bindTooltip(esc(j.name) + " (zone only: effect not simulated)", { sticky: true }).addTo(layer.jammers);
  }
  if (show.route) {
    const pts = s.route.waypoints.map((w) => [w.lat, w.lon]);
    L.polyline(pts, { color: "#ffffff", weight: 6, opacity: 0.9 }).addTo(layer.route);
    L.polyline(pts, { color: css("--drone") || "#257de0", weight: 3, dashArray: "8 6" })
      .bindTooltip("Drone route, " + (s.route.length_m / 1000).toFixed(1) + " km at " +
                   s.route.waypoints[0].height + " m above ground", { sticky: true }).addTo(layer.route);
    const from = s.scenario.request.from, to = s.scenario.request.to;
    for (const [p, letter] of [[from, "A"], [to, "B"]]) {
      L.marker([p.lat, p.lon], { icon: L.divIcon({ className: "", iconSize: [24, 24], iconAnchor: [12, 12],
        html: '<div class="veh" style="width:24px;height:24px;background:#191919">' + letter + "</div>" }) })
        .bindTooltip(esc(p.name), { direction: "top" }).addTo(layer.route);
    }
    if (!fitted) { map.fitBounds(L.latLngBounds(pts).pad(0.25)); fitted = true; }
  }
}

function drawTraffic() {
  layer.traffic.clearLayers();
  const labelled = [];
  let adsb = 0, rid = 0, live = 0, hidden = 0;
  for (const a of traffic.aircraft || []) {
    if (a.lat == null || a.class === "vehicle") continue;
    const isRid = String(a.surveillance || "").startsWith("rid");
    if (a.live) live++; else if (isRid) rid++; else adsb++;
    if (!a.observed) hidden++;
    if (!show[a.live ? "live" : isRid ? "rid" : "adsb"]) continue;
    const color = a.live ? LIVE : isRid ? "#00866c" : "#191919";
    const shape = isRid
      ? '<circle cx="11" cy="11" r="5" fill="' + (a.observed ? color : "none") + '" stroke="' + color + '" stroke-width="2"' +
        (a.observed ? "" : ' stroke-dasharray="2 2"') + "/>"
      : '<path d="M11 2 L17 19 L11 15 L5 19 Z" fill="' + (a.observed ? color : "none") + '" stroke="' +
        (a.observed ? "#fff" : color) + '" stroke-width="1.5" transform="rotate(' + (a.track_deg || 0) + ' 11 11)"/>';
    const name = a.callsign || (a.ids && a.ids.uas_id) || a.icao24;
    const short = name.length > 11 ? name.slice(0, 10) + "\u2026" : name;
    // A label only where it does not sit on one already drawn (a swarm is a cluster); the
    // marker itself, hollow and dashed, says "not observed", and the tooltip says the rest.
    const at = map.latLngToContainerPoint([a.lat, a.lon]);
    const clear = !labelled.some(p => Math.abs(p.x - at.x) < 90 && Math.abs(p.y - at.y) < 16);
    if (clear) labelled.push(at);
    const label = clear ? '<div class="ac-label">' + esc(short) + (a.live ? " (live)" : "") + (a.observed ? "" : " (not observed)") + "</div>" : "";
    L.marker([a.lat, a.lon], { icon: L.divIcon({ className: "ac", iconSize: [22, 22], iconAnchor: [11, 11],
      html: "<svg viewBox='0 0 22 22'>" + shape + "</svg>" + label }) })
      .bindTooltip(esc(name) + (a.live ? " (live)" : " (sim)") + "<br>" + (isRid ? "Remote ID" : "ADS-B") + ", " + esc(a.class) +
        "<br>" + (a.agl_m == null ? "" : Math.round(a.agl_m) + " m above ground, ") + Math.round(a.speed_ms || 0) + " m/s" +
        "<br>" + (a.observed ? "seen by " + esc((a.seen_by || []).join(", ")) : "<b>no working node sees this</b>"),
        { direction: "top", offset: [0, -8] })
      .addTo(layer.traffic);
  }
  $("count-adsb").textContent = adsb;
  $("count-rid").textContent = rid;
  if ($("count-live")) $("count-live").textContent = live;
  const h = traffic.health || {};
  const real = traffic.live, rh = (real && real.health) || {};
  // The live feed first, and its reason whenever it is not healthy: a feed that has stopped must
  // not read as a clear sky.
  $("feed").textContent = (real ? "Live: " + real.source + ", feed " + (rh.state || "starting") +
    (rh.state && rh.state !== "healthy" ? " (" + rh.reason + ")" : "") + ". " : "") +
    "Traffic: generated (" + (traffic.source || "mock") + "), feed " + (h.state || "starting") +
    (hidden ? ". " + hidden + " not observed by any working node (drawn hollow)." : ".");
}

// ---- panels ----------------------------------------------------------------------------------
function drawRequest() {
  const q = state.scenario.request, p = state.scenario.policy;
  $("request").innerHTML = "<h2>Delivery request</h2>" +
    '<div class="request-line">' + esc(q.cargo || "Delivery") + "</div>" +
    "<div>" + esc(q.from.name) + " &rarr; " + esc(q.to.name) + "</div>" +
    '<div class="small">Requested by ' + esc(q.requested_by || "dispatch") + "</div>" +
    '<div class="policy"><b>Policy:</b> use the drone only if the simulation shows it arriving with at least ' +
    esc(p.min_reserve_pct) + "% battery in reserve.</div>";
}

function drawLayers() {
  const rows = [
    ["road", "Road traffic", "mock", '<span class="swatch" style="background:#f18a59"></span>', ""],
    ...(state.live ? [["live", "ADS-B aircraft", "live", '<span style="color:' + LIVE + '">&#9650;</span>',
      '<span class="count" id="count-live">0</span>']] : []),
    ["adsb", "ADS-B aircraft", "generated", "&#9650;", '<span class="count" id="count-adsb">0</span>'],
    ["rid", "Remote ID drones", "generated", "&#9679;", '<span class="count" id="count-rid">0</span>'],
    ["nodes", "Observation nodes", "mock", '<span class="swatch" style="background:#6a4ce2"></span>',
     '<span class="count">' + state.nodes.list.filter((n) => n.up).length + " of " + state.nodes.list.length + " up</span>"],
    ["route", "Drone route", "", '<span class="swatch" style="background:var(--drone)"></span>', ""]];
  if (state.live) {
    $("traffic-note").textContent = "Aircraft marked (live) are real, from " + state.live + "; every other one is generated.";
    $("demo-note").textContent = "Demonstration: mocked data sources, live ADS-B";
    $("demo-note").title = "Aircraft marked (live) are real. The wind forecast, road congestion, other traffic, observation nodes and vehicle figures are stand-ins made for this demonstration.";
  }
  $("layers").innerHTML = rows.map(([key, name, tag, mark, extra]) =>
    '<label><input type="checkbox" data-layer="' + key + '"' + (show[key] ? " checked" : "") + "> " + mark + " " + name +
    (tag ? ' <span class="tag">' + tag + "</span>" : "") + extra + "</label>").join("");
  for (const box of $("layers").querySelectorAll("input")) {
    box.onchange = () => { show[box.dataset.layer] = box.checked; drawStatic(); drawTraffic(); };
  }
}

function drawAdvisor() {
  const list = state.advisor.filter((f) => f.id !== "airspace_unchecked");
  $("advisor").innerHTML = list.length ? list.map((f) => {
    const sv = SEVERITY[f.severity] || SEVERITY.info;
    return '<li class="sev-' + esc(f.severity) + '"><span class="icon" aria-hidden="true">' + sv.icon + "</span>" +
      '<span class="title">' + esc(f.title) + '<span class="sev">' + sv.word + "</span></span>" +
      "<span>" + esc(f.text) + "</span></li>";
  }).join("") : '<li class="sev-info"><span class="icon">i</span><span class="title">Nothing to flag</span><span>No wind, traffic, coverage or airspace concerns on this route.</span></li>';
}

// A small line chart. One series, so the title names it and there is no legend.
function lineChart(el, rows, opt) {
  const W = 420, H = 150, L0 = 34, R = 12, T = 12, B = 26;
  const xs = rows.map(opt.x), ys = rows.map(opt.y);
  const x0 = 0, x1 = Math.max(...xs, 1e-9);
  let y0 = Math.min(0, ...ys), y1 = Math.max(...ys, opt.yMin || 0);
  if (opt.yMax != null) y1 = opt.yMax;
  if (y1 - y0 < 1e-9) y1 = y0 + 1;
  const px = (v) => L0 + (v - x0) / (x1 - x0) * (W - L0 - R);
  const py = (v) => T + (1 - (v - y0) / (y1 - y0)) * (H - T - B);
  const ticks = opt.yTicks || [y0, (y0 + y1) / 2, y1];
  let svg = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc(opt.label) + '">';
  for (const t of ticks) {
    svg += '<line x1="' + L0 + '" x2="' + (W - R) + '" y1="' + py(t) + '" y2="' + py(t) + '" stroke="' + css("--line") + '"/>' +
           '<text x="' + (L0 - 6) + '" y="' + (py(t) + 4) + '" text-anchor="end">' + opt.yFmt(t) + "</text>";
  }
  for (const t of opt.xTicks(x1)) {
    const edge = px(t) > W - R - 20;
    svg += '<text x="' + (edge ? W - R : px(t)) + '" y="' + (H - 8) + '" text-anchor="' + (edge ? "end" : "middle") + '">' + opt.xFmt(t) + "</text>";
  }
  if (opt.threshold != null) {
    svg += '<line x1="' + L0 + '" x2="' + (W - R) + '" y1="' + py(opt.threshold) + '" y2="' + py(opt.threshold) +
           '" stroke="' + css("--ink") + '" stroke-width="1.5" stroke-dasharray="5 4"/>' +
           '<text class="lab" x="' + (W - R) + '" y="' + (py(opt.threshold) - 5) + '" text-anchor="end">' + esc(opt.thresholdLabel) + "</text>";
  }
  svg += '<polyline fill="none" stroke="' + opt.color + '" stroke-width="2" stroke-linejoin="round" points="' +
         rows.map((r) => px(opt.x(r)).toFixed(1) + "," + py(opt.y(r)).toFixed(1)).join(" ") + '"/>';
  const last = rows[rows.length - 1];
  svg += '<circle cx="' + px(opt.x(last)) + '" cy="' + py(opt.y(last)) + '" r="4" fill="' + opt.color + '" stroke="' + css("--surface") + '" stroke-width="2"/>' +
         '<text class="lab" x="' + (px(opt.x(last)) - 8) + '" y="' + (py(opt.y(last)) - 8) + '" text-anchor="end">' + esc(opt.endLabel(last)) + "</text>";
  svg += '<line class="cross" y1="' + T + '" y2="' + (H - B) + '" stroke="' + css("--ink2") + '" visibility="hidden"/>' +
         '<circle class="dot" r="4" fill="' + opt.color + '" stroke="' + css("--surface") + '" stroke-width="2" visibility="hidden"/>' +
         '<rect x="' + L0 + '" y="' + T + '" width="' + (W - L0 - R) + '" height="' + (H - T - B) + '" fill="transparent"/></svg>';
  el.innerHTML = svg;
  const node = el.querySelector("svg"), cross = node.querySelector(".cross"), dot = node.querySelector(".dot");
  node.onmousemove = (evt) => {
    const box = node.getBoundingClientRect();
    const v = x0 + ((evt.clientX - box.left) / box.width * W - L0) / (W - L0 - R) * (x1 - x0);
    let best = rows[0];
    for (const r of rows) if (Math.abs(opt.x(r) - v) < Math.abs(opt.x(best) - v)) best = r;
    cross.setAttribute("x1", px(opt.x(best))); cross.setAttribute("x2", px(opt.x(best)));
    dot.setAttribute("cx", px(opt.x(best))); dot.setAttribute("cy", py(opt.y(best)));
    cross.setAttribute("visibility", "visible"); dot.setAttribute("visibility", "visible");
    tip(evt, opt.tip(best));
  };
  node.onmouseleave = () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip(null); };
}

function drawWind() {
  const w = state.wind;
  $("wind-tag").textContent = "mock";
  const site = (s) => esc(s.name) + ": " + Math.round(s.speed_ms) + " m/s gusting " + Math.round(s.gust_ms) +
    " from " + String(Math.round(s.from_deg)).padStart(3, "0") + "&deg;";
  $("wind-sites").innerHTML = "Stands for the " + esc(w.stands_for || "forecast") + ". Surface wind: " + site(w.sites.from) + ". " + site(w.sites.to) +
    ".<br><b style='color:var(--ink)'>Headwind at flight altitude along the route (m/s)</b>";
  if (!w.profile.length) { $("wind-chart").textContent = ""; return; }
  lineChart($("wind-chart"), w.profile, {
    label: "Headwind along the route", color: css("--drone"),
    x: (r) => r.dist_m / 1000, y: (r) => r.headwind_ms, yMin: 15,
    yFmt: (v) => v.toFixed(0), xFmt: (v) => v + " km", xTicks: (m) => [0, 4, 8, 12, 16, 20, 24].filter((t) => t <= m),
    yTicks: [0, 5, 10, 15], endLabel: (r) => r.headwind_ms.toFixed(1) + " m/s",
    tip: (r) => "km " + (r.dist_m / 1000).toFixed(1) + "<br>headwind <b>" + r.headwind_ms.toFixed(1) + " m/s</b><br>wind " +
      r.speed_ms.toFixed(1) + " m/s from " + Math.round(r.from_deg) + "&deg;, gusts " + r.gust_ms.toFixed(1) });
}

function drawResult() {
  const r = state.result;
  $("stale").hidden = !state.result_stale;
  $("result").hidden = !r;
  if (!r) { layer.vehicles.clearLayers(); return; }
  const d = r.drone, a = r.ambulance, v = r.verdict, reserve = v.min_reserve_pct;
  const pct = Math.max(0, d.battery_end_pct);
  $("card-drone").innerHTML = '<div class="who">' + esc(d.name) + "</div>" +
    (d.arrived ? '<div class="big">' + (d.duration_s / 60).toFixed(0) + ' <span class="unit">min</span></div>'
               : '<div class="big">&mdash;</div>') +
    '<div class="meter" title="Battery at landing against the reserve"><i style="width:' + pct + '%"></i><b style="left:' + reserve + '%"></b></div>' +
    '<div class="line">Lands with <b style="color:var(--ink)">' + pct.toFixed(0) + "%</b> battery; reserve is " + reserve + "%</div>" +
    '<div class="status ' + (v.drone_allowed ? "ok" : "bad") + '">' + (v.drone_allowed ? "&#10003; Meets the reserve rule" : "&#10007; Fails the reserve rule") + "</div>" +
    '<div class="line">' + (d.distance_m / 1000).toFixed(1) + " km, mean headwind " + d.mean_headwind_ms.toFixed(1) + " m/s" +
    (d.arrived ? "" : ". Does not complete the trip") + "</div>";
  $("card-ambulance").innerHTML = '<div class="who">' + esc(a.name) + "</div>" +
    '<div class="big">' + (a.duration_s / 60).toFixed(0) + ' <span class="unit">min</span></div>' +
    '<div class="line" style="margin-top:19px">' + (a.distance_m / 1000).toFixed(1) + " km by road, " + (a.mean_speed_ms * 2.237).toFixed(0) + " mph average</div>" +
    '<div class="status ok">&#10003; No battery constraint</div>' +
    '<div class="line">Ordinary traffic would take ' + (a.ordinary_traffic_s / 60).toFixed(0) + " min</div>";
  $("verdict").innerHTML = "<strong>Send the " + esc(v.vehicle) + "</strong>" + esc(v.reason);
  $("verdict").style.borderLeftColor = css(v.vehicle === "drone" ? "--drone" : "--ambulance");
  const rows = d.timeline;
  lineChart($("battery-chart"), rows, {
    label: "Drone battery over the trip", color: css("--drone"),
    x: (p) => p.t / 60, y: (p) => Math.max(0, p.battery_pct), yMax: 100, yTicks: [0, 25, 50, 75, 100],
    yFmt: (t) => t + "%", xFmt: (t) => t + " min", xTicks: (m) => [0, 5, 10, 15, 20, 25, 30].filter((t) => t <= m),
    threshold: reserve, thresholdLabel: "reserve " + reserve + "%",
    endLabel: (p) => Math.max(0, p.battery_pct).toFixed(0) + "% at landing",
    tip: (p) => mmss(p.t) + "<br>battery <b>" + Math.max(0, p.battery_pct).toFixed(0) + "%</b><br>headwind " +
      p.headwind_ms.toFixed(1) + " m/s, airspeed " + p.airspeed_ms.toFixed(0) + " m/s<br>" + Math.round(p.power_w) + " W" });
  $("scrub").max = Math.ceil(Math.max(d.duration_s, a.duration_s));
  drawVehicles();
}

function at(rows, t) {
  if (!rows.length) return null;
  if (t <= rows[0].t) return rows[0];
  for (let i = 1; i < rows.length; i++) {
    if (t <= rows[i].t) {
      const a = rows[i - 1], b = rows[i], k = (t - a.t) / Math.max(1e-9, b.t - a.t);
      return Object.assign({}, b, { lon: a.lon + (b.lon - a.lon) * k, lat: a.lat + (b.lat - a.lat) * k,
        battery_pct: a.battery_pct == null ? null : a.battery_pct + (b.battery_pct - a.battery_pct) * k });
    }
  }
  return rows[rows.length - 1];
}

function drawVehicles() {
  layer.vehicles.clearLayers();
  const r = state && state.result;
  if (!r) return;
  const t = play.t;
  const d = at(r.drone.timeline, t), a = at(r.ambulance.timeline, t);
  const mark = (p, color, letter, text) => L.marker([p.lat, p.lon], { zIndexOffset: 500,
    icon: L.divIcon({ className: "", iconSize: [26, 26], iconAnchor: [13, 13],
      html: '<div class="veh" style="width:26px;height:26px;background:' + color + '">' + letter + "</div>" }) })
    .bindTooltip(text, { permanent: true, direction: "right", offset: [12, 0] }).addTo(layer.vehicles);
  if (d) mark(d, css("--drone"), "D", "Drone " + Math.max(0, d.battery_pct).toFixed(0) + "%" +
    (t >= r.drone.duration_s ? (r.drone.arrived ? " (arrived " + mmss(r.drone.duration_s) + ")" : " (down)") : ""));
  if (a) mark(a, css("--ambulance"), "A", "Ambulance" + (t >= r.ambulance.duration_s ? " (arrived " + mmss(r.ambulance.duration_s) + ")" : ""));
  $("clock").textContent = mmss(t);
  $("scrub").value = Math.round(t);
}

function drawChallenges() {
  const sel = $("challenge-type");
  if (!sel.options.length) {
    sel.innerHTML = state.catalog.map((c) => '<option value="' + esc(c.type) + '">' + esc(c.label) + "</option>").join("");
    sel.onchange = drawChallengeParams;
    drawChallengeParams();
  }
  const list = state.scenario.challenges;
  $("challenges").innerHTML = list.length ? list.map((c) => "<li><b>" + esc(c.label) + "</b><br><span class='small'>" +
    esc(c.summary || "") + "</span></li>").join("") : '<li class="small">No challenges injected.</li>';
}

function drawChallengeParams() {
  const c = state.catalog.find((x) => x.type === $("challenge-type").value);
  $("challenge-desc").textContent = c.description;
  $("challenge-params").innerHTML = Object.entries(c.params).map(([key, p]) =>
    "<label for='p-" + key + "'>" + esc(p.label) + "</label>" + (p.text
      ? "<input id='p-" + key + "' data-key='" + key + "' type='text' value='" + esc(p.default) + "'>"
      : "<input id='p-" + key + "' data-key='" + key + "' type='number' min='" + p.min + "' max='" + p.max + "' step='" + p.step + "' value='" + p.default + "'>")).join("");
}

function drawFlight(f) {
  $("fly").disabled = f.running;
  $("stop").disabled = !f.running;
  const l = f.latest || {};
  const cell = (name, value) => "<div>" + name + "<b>" + value + "</b></div>";
  let html = "";
  if (f.started_at) {
    const status = f.running ? (f.state ? f.state.to : "Starting") : (f.exit_code === 0 ? "Finished" : "Stopped (code " + f.exit_code + ")");
    html += cell("Operation", esc(status)) +
      cell("Battery (model)", l.battery_pct == null ? "&ndash;" : Math.max(0, l.battery_pct).toFixed(0) + "%") +
      cell("Headwind", l.headwind_ms == null ? "&ndash;" : l.headwind_ms.toFixed(1) + " m/s") +
      cell("Ground speed", l.ground_ms == null ? "&ndash;" : l.ground_ms.toFixed(1) + " m/s") +
      cell("Airspeed", l.airspeed_ms == null ? "&ndash;" : l.airspeed_ms.toFixed(1) + " m/s") +
      cell("Flight time", l.t == null ? "&ndash;" : mmss(l.t));
    if (f.end) html += '<div class="wide">Landed with <b style="display:inline">' + f.end.battery_end_pct.toFixed(0) + "%</b> by the model; reserve " +
      f.end.min_reserve_pct + "%: " + (f.end.meets_reserve ? "met" : "<span class='warn-text'>not met</span>") + "</div>";
    if (f.rate) html += '<div class="wide">' + esc(f.rate) + "</div>";
  }
  $("flight").innerHTML = html;
  $("flight-log").hidden = !f.started_at;
  if (f.started_at) { const log = $("flight-log"); log.textContent = f.log.join("\n"); log.scrollTop = log.scrollHeight; }
  layer.flown.clearLayers();
  if (f.track && f.track.length > 1) {
    L.polyline(f.track.map((p) => [p[1], p[0]]), { color: "#0e3d7e", weight: 4 }).addTo(layer.flown);
    const p = f.track[f.track.length - 1];
    L.circleMarker([p[1], p[0]], { radius: 7, color: "#fff", weight: 2, fillColor: "#0e3d7e", fillOpacity: 1 })
      .bindTooltip("In the simulator" + (l.battery_pct == null ? "" : ": " + Math.max(0, l.battery_pct).toFixed(0) + "%"),
                   { permanent: true, direction: "left", offset: [-10, 0] }).addTo(layer.flown);
  }
}

function drawAll(s) {
  state = s;
  const sel = $("scenario");
  sel.innerHTML = s.scenarios.map((x) => '<option value="' + esc(x.file) + '"' + (x.file === s.scenario.file ? " selected" : "") + ">" + esc(x.name) + "</option>").join("");
  drawRequest(); drawLayers(); drawStatic(); drawTraffic(); drawWind(); drawAdvisor(); drawResult(); drawChallenges(); drawFlight(s.flight);
}

// ---- actions ---------------------------------------------------------------------------------
async function act(path, body, button) {
  if (button) button.disabled = true;
  try { drawAll(await api(path, body || {})); } catch (e) { toast(e.message); } finally { if (button) button.disabled = false; }
}

$("run").onclick = () => { play.t = 0; play.on = false; $("play").textContent = "Play on map"; act("/api/run", {}, $("run")); };
$("inject").onclick = () => {
  const params = {};
  for (const input of $("challenge-params").querySelectorAll("input")) params[input.dataset.key] = input.value;
  act("/api/challenge", { type: $("challenge-type").value, params }, $("inject"));
};
$("reset").onclick = () => act("/api/reset", {}, $("reset"));
$("scenario").onchange = () => { fitted = false; play.t = 0; act("/api/reset", { scenario: $("scenario").value }); };
$("play").onclick = () => {
  const r = state.result; if (!r) return;
  if (play.t >= Math.max(r.drone.duration_s, r.ambulance.duration_s)) play.t = 0;
  play.on = !play.on; play.last = performance.now();
  $("play").textContent = play.on ? "Pause" : "Play on map";
};
$("scrub").oninput = () => { play.t = Number($("scrub").value); drawVehicles(); };
$("fly").onclick = async () => {
  try { drawFlight(await api("/api/fly", { time_scale: Number($("time-scale").value) })); } catch (e) { toast(e.message); }
};
$("stop").onclick = async () => { try { drawFlight(await api("/api/fly/stop", {})); } catch (e) { toast(e.message); } };

function frame(now) {
  if (play.on && state && state.result) {
    const r = state.result, end = Math.max(r.drone.duration_s, r.ambulance.duration_s);
    play.t = Math.min(end, play.t + (now - play.last) / 1000 * Number($("speed").value));
    if (play.t >= end) { play.on = false; $("play").textContent = "Play on map"; }
    drawVehicles();
  }
  play.last = now;
  requestAnimationFrame(frame);
}

async function poll() {
  try {
    traffic = await api("/api/traffic");
    if (state) drawTraffic();
    const f = await api("/api/flight");
    if (state && (f.running || (state.flight && state.flight.running) || f.started_at !== (state.flight || {}).started_at)) {
      state.flight = f; drawFlight(f);
    }
  } catch (e) { /* the server is restarting; try again */ }
  setTimeout(poll, 1000);
}

// The advisor's traffic findings change as aircraft move, so the whole state is asked for now and then.
setInterval(async () => { try { if (!play.on) { const s = await api("/api/state"); state.advisor = s.advisor; drawAdvisor(); } } catch (e) { /* later */ } }, 8000);

api("/api/state").then((s) => { drawAll(s); poll(); requestAnimationFrame(frame); }).catch((e) => toast(e.message));
