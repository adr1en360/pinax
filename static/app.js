// Pinax console behaviour: poll the run, append new trace rows, keep the detail in sync.
// No framework, no build step. Everything is textContent so a hostile document cannot
// inject markup into the console.

(function () {
  "use strict";

  var statusEl = document.getElementById("status");
  var wordEl = document.getElementById("status-word");
  var runBtn = document.getElementById("run-btn");
  var killBtn = document.getElementById("kill-btn");
  var listEl = document.getElementById("events");
  var traceEl = document.getElementById("trace");
  var selectedRun = listEl ? listEl.dataset.run || "" : "";
  var selectedId = null;
  var seen = new Set();
  var timer = null;

  function fmtCost(n) {
    return "$" + Number(n || 0).toFixed(4);
  }

  function setStatus(busy, killed) {
    if (!statusEl) return;
    var word = killed ? "stopped" : busy ? "running" : "idle";
    statusEl.dataset.state = killed ? "killed" : busy ? "running" : "idle";
    if (wordEl) wordEl.textContent = word;
    if (killBtn) killBtn.disabled = !busy && !killed;
    if (runBtn) {
      runBtn.disabled = busy;
      runBtn.textContent = busy ? "Running" : "Start run";
    }
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function buildRow(e) {
    var li = el("li", "event");
    li.tabIndex = 0;
    li.dataset.id = e.id;
    li.dataset.step = e.step;
    li.dataset.tool = e.tool;
    li.dataset.rule = e.rule;
    li.dataset.status = e.status;
    li.dataset.at = e.at;
    li.dataset.item = e.item;
    li.dataset.cost = e.cost;
    li.dataset.duration = e.duration;
    li.dataset.hash = e.args_hash;
    li.dataset.result = e.summary;
    li.dataset.args = JSON.stringify(e.args || {});

    li.appendChild(el("span", "t", e.at));
    var what = el("span", "what");
    var line1 = el("span", "line1");
    line1.appendChild(el("span", "step", e.step));
    line1.appendChild(el("span", "tool", e.tool));
    if (e.rule) {
      line1.appendChild(
        el("span", "rule " + (e.status === "blocked" ? "blocked" : e.status === "ok" ? "ok" : ""), e.rule)
      );
    }
    what.appendChild(line1);
    what.appendChild(el("span", "summary", e.summary));
    li.appendChild(what);
    li.appendChild(el("span", "num", fmtCost(e.cost)));
    li.appendChild(el("span", "num dur", e.duration));

    li.addEventListener("click", function () { select(li); });
    li.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        select(li);
      }
    });
    return li;
  }

  function argsText(json) {
    try {
      var obj = JSON.parse(json || "{}");
      var parts = Object.keys(obj).map(function (k) {
        return k + "=" + String(obj[k]).slice(0, 80);
      });
      return parts.length ? parts.join(", ") : "none";
    } catch (err) {
      return "unreadable";
    }
  }

  function renderTrace(li) {
    if (!traceEl || !li) return;
    traceEl.textContent = "";
    var step = li.dataset.step || "";
    var tool = li.dataset.tool || "";
    traceEl.appendChild(el("h2", "trace-title", step + " · " + tool));
    traceEl.appendChild(
      el("div", "trace-sub", [li.dataset.rule, li.dataset.status, li.dataset.at].filter(Boolean).join(" "))
    );

    var dl = el("dl", "kv");
    function pair(label, value, plain) {
      dl.appendChild(el("dt", null, label));
      dl.appendChild(el("dd", plain ? "plain" : null, value || "none"));
    }
    pair("Item", li.dataset.item);
    pair("Args", argsText(li.dataset.args));
    pair("Arg hash", li.dataset.hash);
    pair("Result", li.dataset.result, true);
    pair("Cost", "$" + Number(li.dataset.cost || 0).toFixed(6));
    pair("Time", (li.dataset.duration || "0") + " ms");
    traceEl.appendChild(dl);

    if (li.dataset.status === "blocked") {
      traceEl.appendChild(
        el("div", "callout", "Blocked by " + li.dataset.rule + ". The call did not run, and this audit row is the evidence a human can replay.")
      );
    }
  }

  function select(li) {
    if (!li) return;
    if (selectedId) {
      var prev = listEl.querySelector('.event[data-id="' + selectedId + '"]');
      if (prev) prev.setAttribute("aria-current", "false");
    }
    selectedId = li.dataset.id;
    li.setAttribute("aria-current", "true");
    renderTrace(li);
  }

  function nearBottom() {
    return listEl.scrollHeight - listEl.scrollTop - listEl.clientHeight < 80;
  }

  function syncEvents(events) {
    if (!listEl) return;
    var stick = nearBottom();
    var added = 0;
    events.forEach(function (e) {
      if (seen.has(String(e.id))) return;
      seen.add(String(e.id));
      listEl.appendChild(buildRow(e));
      added += 1;
    });
    if (added && stick) listEl.scrollTop = listEl.scrollHeight;
    if (!selectedId && listEl.lastElementChild) select(listEl.lastElementChild);
    if (added && selectedId) {
      var current = listEl.querySelector('.event[data-id="' + selectedId + '"]');
      if (current) current.setAttribute("aria-current", "true");
    }
  }

  function apply(data) {
    setStatus(data.busy, data.killed);
    syncEvents(data.events || []);
  }

  function poll() {
    var url = "/api/state" + (selectedRun ? "?run=" + encodeURIComponent(selectedRun) : "");
    fetch(url, { headers: { accept: "application/json" } })
      .then(function (r) { return r.json(); })
      .then(apply)
      .catch(function () { /* keep the last good view; a failed poll is not an error state */ });
  }

  function startPolling() {
    if (timer) clearInterval(timer);
    timer = setInterval(poll, 2000);
  }

  document.querySelectorAll(".run").forEach(function (btn) {
    btn.addEventListener("click", function () {
      window.location.href = "/?run=" + encodeURIComponent(btn.dataset.run);
    });
  });

  document.querySelectorAll('[data-action="run"]').forEach(function (btn) {
    btn.addEventListener("click", function () { runBtn && runBtn.click(); });
  });

  if (runBtn) {
    runBtn.addEventListener("click", function () {
      runBtn.disabled = true;
      fetch("/api/run", { method: "POST" })
        .then(function (r) { return r.json(); })
        .then(function () { poll(); })
        .catch(function () { runBtn.disabled = false; });
    });
  }

  if (killBtn) {
    killBtn.addEventListener("click", function () {
      fetch("/api/kill", { method: "POST" })
        .then(function (r) { return r.json(); })
        .then(function () { poll(); });
    });
  }

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) {
      if (timer) clearInterval(timer);
      timer = null;
    } else {
      poll();
      startPolling();
    }
  });

  if (listEl && listEl.lastElementChild) select(listEl.lastElementChild);
  poll();
  startPolling();
})();
