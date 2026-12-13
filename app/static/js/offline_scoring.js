(function () {
  "use strict";
  var KEY = "bpl-offline-scoring-queue";
  var indicator = null;

  function queue() {
    try { return JSON.parse(localStorage.getItem(KEY) || "[]"); }
    catch (e) { return []; }
  }
  function save(items) {
    localStorage.setItem(KEY, JSON.stringify(items));
  }
  function setStatus(text) {
    if (!indicator) {
      indicator = document.createElement("div");
      indicator.className = "flash warn";
      indicator.style.position = "fixed";
      indicator.style.bottom = "12px";
      indicator.style.left = "12px";
      indicator.style.right = "12px";
      indicator.style.zIndex = "100";
      document.body.appendChild(indicator);
    }
    indicator.textContent = text;
  }
  function clearStatusIfEmpty() {
    var items = queue();
    if (!items.length && indicator) { indicator.remove(); indicator = null; }
  }

  document.addEventListener("htmx:beforeRequest", function (event) {
    var detail = event.detail;
    var path = detail.requestConfig ? detail.requestConfig.path : "";
    if (navigator.onLine || !/\\/score(?:\\/|$)|\/matches\/\d+\/score/.test(path)) { return; }
    var parameters = detail.parameters || {};
    var items = queue();
    items.push({
      url: path,
      body: new URLSearchParams(parameters).toString(),
      createdAt: Date.now(),
    });
    save(items);
    setStatus("Offline: scoring tap queued. It will sync when connected.");
    event.preventDefault();
  });

  document.addEventListener("htmx:sendError", function (event) {
    var detail = event.detail;
    var path = detail.requestConfig ? detail.requestConfig.path : "";
    if (!/\\/score(?:\\/|$)|\/matches\/\d+\/score/.test(path)) { return; }
  });

  async function syncQueue() {
    var items = queue();
    if (!items.length) { clearStatusIfEmpty(); return; }
    setStatus("Syncing " + items.length + " queued scoring tap(s)...");
    var remaining = [];
    for (var i = 0; i < items.length; i++) {
      try {
        var response = await fetch(items[i].url, {
          method: "POST",
          headers: {
            "Content-Type": "application/x-www-form-urlencoded",
            "HX-Request": "true",
            "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]')?.content || "",
          },
          body: items[i].body,
          credentials: "same-origin",
        });
        if (!response.ok) { remaining.push(items[i]); }
      } catch (e) {
        remaining.push(items[i]);
      }
    }
    save(remaining);
    if (remaining.length) { setStatus("Offline: " + remaining.length + " tap(s) remain queued."); }
    else {
      setStatus("Queued scoring taps synced.");
      setTimeout(clearStatusIfEmpty, 2500);
      if (window.htmx) { htmx.trigger(document.body, "offlineSynced"); }
    }
  }

  window.addEventListener("online", syncQueue);
  window.addEventListener("load", function () {
    if (navigator.onLine) { syncQueue(); }
  });
  setInterval(function () {
    if (navigator.onLine) { syncQueue(); }
  }, 15000);
})();
