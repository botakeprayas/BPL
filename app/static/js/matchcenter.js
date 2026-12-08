/* Match Center: live updates over a WebSocket, with automatic reconnect and a 5 second polling fallback.
   The server sends a tiny {"type":"update"} message; this script then re-fetches the visible tab. */
(function () {
  "use strict";
  var root = document.getElementById("mc");
  if (!root) { return; }
  var matchId = root.getAttribute("data-match");
  var panel = document.getElementById("mc-panel");
  var dot = document.getElementById("mc-conn");
  var note = document.getElementById("mc-note");
  var tabLinks = Array.prototype.slice.call(root.querySelectorAll("nav [data-tab]"));
  var VALID = ["live", "scorecard", "commentary", "summary"];
  var current = root.getAttribute("data-tab") || "live";
  var innings = null;
  var lastVersion = root.getAttribute("data-version") || "";
  var ws = null, wsOpen = false, retry = 0, pollTimer = null, pingTimer = null, reconnectTimer = null, charts = [];

  function setConn(state, text) {
    if (dot) { dot.className = "dot " + state; dot.title = text; }
    if (note) { note.textContent = text; }
  }

  /* ---------- charts (Chart.js is optional: the page works without it) ---------- */
  function destroyCharts() {
    charts.forEach(function (c) { c.destroy(); });
    charts = [];
  }
  function renderCharts() {
    destroyCharts();
    var el = document.getElementById("chart-data");
    if (!el || !window.Chart) { return; }
    var data;
    try { data = JSON.parse(el.textContent); } catch (e) { return; }
    var colors = ["#0b5d3b", "#1e6091", "#f5a623", "#b3261e"];
    var common = { responsive: true, maintainAspectRatio: false, animation: false,
                   scales: { x: { title: { display: true, text: "Over" } } }, plugins: { legend: { position: "bottom" } } };
    function make(id, type, field, extra) {
      var canvas = document.getElementById(id);
      if (!canvas) { return; }
      var datasets = data.innings.map(function (inn, i) {
        var base = { label: inn.label, data: inn[field], borderColor: colors[i % 4], backgroundColor: colors[i % 4], spanGaps: false };
        return Object.assign(base, extra ? extra(inn, i) : {});
      });
      charts.push(new Chart(canvas, { type: type, data: { labels: data.labels, datasets: datasets }, options: common }));
    }
    var wicketDots = function (inn) {   /* a red dot on the overs where a wicket fell */
      return { tension: 0.25, pointRadius: inn.wickets.map(function (w) { return w ? 6 : 3; }),
               pointBackgroundColor: inn.wickets.map(function (w) { return w ? "#b3261e" : "#ffffff"; }) };
    };
    make("chart-worm", "line", "cum", wicketDots);
    make("chart-rr", "line", "crr", function () { return { tension: 0.25 }; });
    make("chart-bars", "bar", "runs");
  }

  /* ---------- loading a tab ---------- */
  function tabUrl(name) {
    var url = "/m/" + matchId + "/tab/" + name;
    return name === "commentary" && innings ? url + "?inn=" + innings : url;
  }
  function loadTab(name) {
    return fetch(tabUrl(name), { cache: "no-store", headers: { "X-Requested-With": "fetch" } })
      .then(function (r) {
        if (!r.ok) { throw new Error("HTTP " + r.status); }
        var v = r.headers.get("X-Match-Version");
        if (v) { lastVersion = v; }
        return r.text();
      })
      .then(function (html) {
        if (name !== current) { return; }          /* the visitor already moved to another tab */
        panel.innerHTML = html;
        renderCharts();
      })
      .catch(function () { /* keep showing what we have; the next update tries again */ });
  }
  function refresh() { return loadTab(current); }

  function checkVersion() {
    fetch("/m/" + matchId + "/version", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { if (j && j.v !== lastVersion) { refresh(); } })
      .catch(function () { /* offline: try again on the next tick */ });
  }

  /* ---------- polling fallback: every 5 s without a WebSocket, every 30 s as a safety net with one ---------- */
  function startPolling() {
    if (pollTimer) { clearInterval(pollTimer); }
    pollTimer = setInterval(checkVersion, wsOpen ? 30000 : 5000);
  }

  /* ---------- WebSocket with automatic reconnect ---------- */
  function connect() {
    if (!("WebSocket" in window)) { setConn("polling", "Updating every 5 seconds"); startPolling(); return; }
    var proto = location.protocol === "https:" ? "wss://" : "ws://";
    try { ws = new WebSocket(proto + location.host + "/ws/m/" + matchId); } catch (e) { scheduleReconnect(); return; }
    ws.onopen = function () {
      wsOpen = true; retry = 0;
      setConn("live", "Live");
      startPolling();
      checkVersion();                               /* catch up on anything missed while disconnected */
      if (pingTimer) { clearInterval(pingTimer); }
      pingTimer = setInterval(function () { if (ws && ws.readyState === 1) { ws.send("ping"); } }, 25000);
    };
    ws.onmessage = function (e) {
      var msg; try { msg = JSON.parse(e.data); } catch (err) { return; }
      if (msg.type === "update") { refresh(); }
    };
    ws.onclose = function () {
      wsOpen = false;
      if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
      setConn("polling", "Reconnecting... updating every 5 seconds");
      startPolling();
      scheduleReconnect();
    };
    ws.onerror = function () { try { ws.close(); } catch (e) { /* already closed */ } };
  }
  function scheduleReconnect() {
    if (reconnectTimer) { clearTimeout(reconnectTimer); }
    var wait = Math.min(15000, 1000 * Math.pow(2, retry++));   /* 1 s, 2 s, 4 s ... up to 15 s */
    reconnectTimer = setTimeout(connect, wait);
  }

  /* ---------- tabs, innings buttons, share ---------- */
  function showTab(name) {
    if (VALID.indexOf(name) < 0) { name = "live"; }
    current = name;
    tabLinks.forEach(function (a) { a.classList.toggle("on", a.getAttribute("data-tab") === name); });
    return loadTab(name);
  }
  tabLinks.forEach(function (a) {
    a.addEventListener("click", function (e) {
      e.preventDefault();
      var name = a.getAttribute("data-tab");
      if (history.replaceState) { history.replaceState(null, "", "#" + name); }
      showTab(name);
    });
  });
  panel.addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest("[data-inn]") : null;
    if (b) { innings = b.getAttribute("data-inn"); loadTab("commentary"); }
  });
  var shareBtn = document.getElementById("mc-share");
  if (shareBtn) {
    shareBtn.addEventListener("click", function () {
      var url = shareBtn.getAttribute("data-url"), title = shareBtn.getAttribute("data-title");
      if (navigator.share) { navigator.share({ title: title, url: url }).catch(function () {}); return; }
      var input = document.getElementById("mc-link");
      if (navigator.clipboard) { navigator.clipboard.writeText(url).then(function () { shareBtn.textContent = "Link copied"; }); }
      else if (input) { input.select(); }
    });
  }
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { checkVersion(); } });

  var hash = (location.hash || "").slice(1);
  if (VALID.indexOf(hash) >= 0 && hash !== current) { showTab(hash); } else { renderCharts(); }
  setConn("connecting", "Connecting...");
  startPolling();
  connect();
})();