// Pinax console behaviour: poll the run, append new trace rows, keep the detail in sync.
// No framework, no build step. Everything is textContent so a hostile document cannot
// inject markup into the console.

(function () {
  "use strict";

  var statusEl = document.getElementById("status");
  var wordEl = document.getElementById("status-word");
  var runBtn = document.getElementById("run-btn");
  var killBtn = document.getElementById("kill-btn");
  var resumeBtn = document.getElementById("resume-btn");
  var bannerEl = document.getElementById("run-banner");
  var listEl = document.getElementById("events");
  var traceEl = document.getElementById("trace");
  var railEl = document.querySelector(".rail");
  var selectedRun = listEl ? listEl.dataset.run || "" : "";
  var selectedId = null;
  var follow = true;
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
    if (killBtn) killBtn.disabled = !busy || killed;
    if (resumeBtn) {
      resumeBtn.hidden = !killed;
      resumeBtn.disabled = busy;
    }
    if (runBtn) {
      runBtn.disabled = busy || killed;
      runBtn.textContent = busy ? "Running" : "Start run";
    }
  }

  function setBanner(message) {
    if (!bannerEl) return;
    if (message) {
      bannerEl.textContent = message;
      bannerEl.hidden = false;
    } else {
      bannerEl.textContent = "";
      bannerEl.hidden = true;
    }
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function statusClass(status) {
    if (status === "ok") return "s-ok";
    if (status === "killed" || status === "error" || status === "cost_cap") return "s-bad";
    return "s-live";
  }

  function buildRunButton(run) {
    var btn = el("button", "run");
    btn.type = "button";
    btn.dataset.run = run.id;
    btn.appendChild(el("span", "run-when", run.when));
    var meta = el("span", "run-meta");
    meta.appendChild(el("span", "run-hash", run.hash));
    meta.appendChild(el("span", "run-status " + statusClass(run.status), run.status));
    btn.appendChild(meta);
    bindRunButton(btn);
    return btn;
  }

  function findRunButton(id) {
    if (!railEl) return null;
    var buttons = railEl.querySelectorAll(".run");
    for (var i = 0; i < buttons.length; i += 1) {
      if (buttons[i].dataset.run === id) return buttons[i];
    }
    return null;
  }

  function syncRuns(runs, selected) {
    if (!railEl) return;
    var empty = railEl.querySelector(".rail-empty");
    if (runs.length && empty) empty.remove();
    runs.forEach(function (run) {
      var btn = findRunButton(run.id);
      if (!btn) {
        btn = buildRunButton(run);
        var first = railEl.querySelector(".run");
        railEl.insertBefore(btn, first || null);
      }
      btn.setAttribute("aria-current", run.id === selected ? "true" : "false");
      var when = btn.querySelector(".run-when");
      var hash = btn.querySelector(".run-hash");
      var status = btn.querySelector(".run-status");
      if (when) when.textContent = run.when || "";
      if (hash) hash.textContent = run.hash || "";
      if (status) {
        status.textContent = run.status || "";
        status.className = "run-status " + statusClass(run.status);
      }
    });
  }

  function bindRunButton(btn) {
    btn.addEventListener("click", function () {
      window.location.href = "/?run=" + encodeURIComponent(btn.dataset.run);
    });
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

    li.addEventListener("click", function () { select(li, false); });
    li.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        select(li, false);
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
    var title = el("h2", "trace-title");
    title.appendChild(el("span", "trace-step", step));
    title.appendChild(el("span", "trace-tool", tool));
    traceEl.appendChild(title);

    var sub = el("div", "trace-sub");
    [li.dataset.status, li.dataset.rule, li.dataset.at].filter(Boolean).forEach(function (part) {
      sub.appendChild(el("span", null, part));
    });
    traceEl.appendChild(sub);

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

  function select(li, auto) {
    if (!li) return;
    if (!auto) follow = false;
    var current = listEl.querySelector('.event[aria-current="true"]');
    if (current) current.setAttribute("aria-current", "false");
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
    if (follow && listEl.lastElementChild) {
      select(listEl.lastElementChild, true);
    } else if (added && selectedId) {
      var current = listEl.querySelector('.event[data-id="' + selectedId + '"]');
      if (current) current.setAttribute("aria-current", "true");
    }
  }

  function apply(data) {
    setStatus(data.busy, data.killed);
    setBanner(data.error);
    if (!selectedRun && data.selected) selectedRun = data.selected;
    syncRuns(data.runs || [], data.selected || selectedRun);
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

  document.querySelectorAll(".run").forEach(bindRunButton);

  document.querySelectorAll('[data-action="run"]').forEach(function (btn) {
    btn.addEventListener("click", function () { runBtn && runBtn.click(); });
  });

  if (runBtn) {
    runBtn.addEventListener("click", function () {
      runBtn.disabled = true;
      setBanner("");
      fetch("/api/run", { method: "POST" })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (data.started) {
            selectedRun = data.run_id || "";
            selectedId = null;
            follow = true;
            seen.clear();
            if (listEl) {
              listEl.textContent = "";
              listEl.dataset.run = selectedRun;
            }
            var empty = document.querySelector(".empty");
            if (empty) empty.remove();
          }
          poll();
        })
        .catch(function () { runBtn.disabled = false; });
    });
  }

  if (killBtn) {
    killBtn.addEventListener("click", function () {
      killBtn.disabled = true;
      fetch("/api/kill", { method: "POST" })
        .then(function (r) { return r.json(); })
        .then(function () { poll(); })
        .catch(function () { killBtn.disabled = false; });
    });
  }

  if (resumeBtn) {
    resumeBtn.addEventListener("click", function () {
      resumeBtn.disabled = true;
      fetch("/api/resume", { method: "POST" })
        .then(function (r) { return r.json(); })
        .then(function () { setStatus(false, false); poll(); })
        .catch(function () { resumeBtn.disabled = false; });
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

  if (listEl) {
    listEl.querySelectorAll(".event").forEach(function (li) {
      seen.add(String(li.dataset.id));
      li.addEventListener("click", function () { select(li, false); });
      li.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          select(li, false);
        }
      });
    });
  }
  if (listEl && listEl.lastElementChild) select(listEl.lastElementChild, true);
  poll();
  startPolling();
})();
