"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const state = {
  accounts: [],
  squads: [],
  regions: [],
  deps: { ok: true, missing: [] },
  job: { running: false, kind: null, started_at: null, last: null },
  version: "—",
  boot: Date.now(),
  filter: "",
  tracker: { total_matches: 0, total_sessions: 0, live: [], live_count: 0 },
};

const MAX_LOG_LINES = 2000;
let selectedSquads = new Set();
let selectedRows = new Set();
let selectedCraft = new Set();

/* ---------------------------------------------------------------- utils */
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
));

function toast(msg, isErr = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.className = "toast show" + (isErr ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (el.className = "toast"), 3200);
}

function fmtTime(ts) {
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 8);
}

function fmtElapsed(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}h ${m}m` : m ? `${m}m ${s}s` : `${s}s`;
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty */ }
  if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
  return data;
}

/* ---------------------------------------------------------------- tabs */
function setView(name) {
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.view === name));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${name}`));
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
  if (name === "console") scrollConsole(true);
}
$$(".tab").forEach((t) => t.addEventListener("click", () => setView(t.dataset.view)));
$("#openConsole").addEventListener("click", (e) => { e.preventDefault(); setView("console"); });
if (location.hash) {
  const name = location.hash.slice(1);
  if ($(`#view-${name}`)) setView(name);
}

/* ---------------------------------------------------------------- status */
function renderStatus() {
  const job = state.job || {};
  const pill = $("#statusPill");
  const meta = $("#statusMeta");
  const stop = $("#stopBtn");
  if (job.running) {
    pill.className = "pill running";
    pill.innerHTML = `<i></i><b>${esc(job.kind || "busy")}</b>`;
    const secs = job.started_at ? Date.now() / 1000 - job.started_at : 0;
    let extra = "";
    if (job.kind === "matches" && job.meta && job.meta.rounds) {
      extra = ` · ${job.meta.squads.length} squad(s) · ${job.meta.rounds} round(s)`;
    } else if (job.kind === "generate" && job.meta && job.meta.count) {
      extra = ` · ${job.meta.count} account(s) · ${job.meta.region}`;
    } else if (job.kind === "craftland" && job.meta) {
      extra = ` · ${job.meta.accounts} account(s) · ${job.meta.minutes}m · ${job.meta.movement}`;
    }
    meta.textContent = `${fmtElapsed(secs)}${extra}`;
    stop.disabled = false;
  } else {
    const last = job.last;
    if (last && last.ended_at && Date.now() / 1000 - last.ended_at < 300) {
      pill.className = "pill " + (last.code === 0 ? "done" : "running");
      pill.innerHTML = `<i></i><b>${last.code === 0 ? "finished" : "exit " + last.code}</b>`;
      meta.textContent = `${last.kind} ended at ${fmtTime(last.ended_at)}`;
    } else {
      pill.className = "pill idle";
      pill.innerHTML = "<i></i><b>idle</b>";
      meta.textContent = "no job running";
    }
    stop.disabled = true;
  }
  $$("#startBtn, #genStart, #installDepsBtn, #craftStart").forEach((b) => (b.disabled = !!job.running));
  $("#statJob").textContent = job.running ? (job.kind || "busy") : "idle";
  $("#statJobSub").textContent = job.running && job.started_at
    ? "started " + fmtTime(job.started_at)
    : job.last ? `last: ${job.last.kind} (${job.last.code})` : "—";
}

setInterval(() => {
  renderStatus();
  if (state.job && state.job.running) {
    $("#sysUptime").textContent = fmtElapsed(Date.now() / 1000 - (state.job.started_at || Date.now() / 1000));
  }
}, 1000);

/* ---------------------------------------------------------------- dashboard */
function renderDashboard() {
  const accounts = state.accounts || [];
  const squads = state.squads || [];
  const ready = squads.filter((s) => s.ready).length;
  $("#statAccounts").textContent = accounts.length;
  const regionSummary = (state.regions || []).slice(0, 3)
    .map((r) => `${r.region} ${r.count}`).join(" · ");
  $("#statRegions").textContent = regionSummary || "no regions";
  $("#statSquads").textContent = ready;
  $("#statSquadsSub").textContent = `${squads.length} total`;
  $("#sysVersion").textContent = "v" + state.version;

  const deps = state.deps || { ok: true, missing: [] };
  $("#statDeps").textContent = deps.ok ? "ready" : "missing";
  $("#statDeps").style.color = deps.ok ? "var(--accent)" : "var(--warn)";
  $("#statDepsSub").textContent = deps.ok ? "all modules importable" : deps.missing.join(", ");
  $("#depsBox").classList.toggle("hidden", deps.ok);
  $("#depsText").textContent = deps.ok ? "" :
    `Missing: ${deps.missing.join(", ")} — install them to run the engine.`;

  const bars = $("#regionBars");
  if (!state.regions.length) {
    bars.innerHTML = `<p class="empty">No accounts yet.</p>`;
  } else {
    const max = Math.max(...state.regions.map((r) => r.count), 1);
    bars.innerHTML = state.regions.map((r) => `
      <div class="bar-row">
        <span class="rn">${esc(r.region)}</span>
        <span class="track"><span class="fill" style="width:${Math.round(r.count / max * 100)}%"></span></span>
        <span class="num">${r.count}</span>
      </div>`).join("");
  }
  renderTracker();
}

/* ------------------------------------------------------------- craftland tracker */
function fmtElapsed(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function renderTracker() {
  const t = state.tracker || { total_matches: 0, live: [] };
  const live = t.live || [];
  const set = (id, value) => { const el = $(id); if (el) el.textContent = value; };
  set("#statMatches", t.total_matches ?? 0);
  set("#statLive", live.length);
  set("#statLiveSub", live.length ? "playing now" : "right now");
  set("#trackMatches", t.total_matches ?? 0);
  set("#trackLive", live.length);
  const box = $("#trackerList");
  if (!box) return;
  if (!live.length) {
    box.innerHTML = `<p class="empty">Koi bot match me nahi hai.</p>`;
    return;
  }
  const now = Date.now() / 1000;
  box.innerHTML = live.map((r) => `
    <div class="trackrow">
      <span class="nm">${esc(r.name || r.account)}</span>
      <span class="mt">match ${esc(r.match || "—")}${r.room ? ` · room ${esc(r.room)}` : ""}</span>
      <span class="tm">${fmtElapsed(now - (r.started_at || now))}</span>
    </div>`).join("");
}

/* ---------------------------------------------------------------- accounts */
function renderAccounts() {
  renderCraftAccounts();
  const tbody = $("#accRows");
  const accounts = state.accounts || [];
  $("#accCount").textContent = accounts.length ? `(${accounts.length})` : "";
  if (!accounts.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty">No accounts saved yet. Generate or import some.</td></tr>`;
    selectedRows.clear();
    syncRowControls();
    return;
  }
  tbody.innerHTML = accounts.map((a) => `
    <tr>
      <td><input type="checkbox" class="row-check" data-index="${a.index}" ${selectedRows.has(a.index) ? "checked" : ""}></td>
      <td>${a.index}</td>
      <td class="name">${esc(a.name)}</td>
      <td>${esc(a.uid)}</td>
      <td><span class="badge">${esc(a.region || "—")}</span></td>
      <td>${a.ingame_id || "—"}</td>
      <td>${a.valid
        ? `<span class="badge ok">ok</span>`
        : `<span class="badge bad">invalid</span>`}</td>
    </tr>`).join("");
  tbody.querySelectorAll(".row-check").forEach((box) => {
    box.addEventListener("change", () => {
      const idx = Number(box.dataset.index);
      if (box.checked) selectedRows.add(idx); else selectedRows.delete(idx);
      syncRowControls();
    });
  });
  syncRowControls();
}

function syncRowControls() {
  $("#deleteSel").disabled = selectedRows.size === 0;
  const all = $$("#accRows .row-check");
  $("#checkAll").checked = all.length > 0 && all.every((b) => b.checked);
}

/* ---------------------------------------------------------------- craftland */
function renderCraftAccounts() {
  const box = $("#craftAccounts");
  const accounts = state.accounts || [];
  const valid = new Set(accounts.map((a) => a.index));
  [...selectedCraft].forEach((i) => { if (!valid.has(i)) selectedCraft.delete(i); });
  $("#craftCount").textContent = selectedCraft.size ? `(${selectedCraft.size})` : "";
  if (!accounts.length) {
    box.innerHTML = `<p class="empty">No accounts yet.</p>`;
    return;
  }
  box.innerHTML = accounts.map((a) => `
    <label>
      <input type="checkbox" class="craft-check" data-index="${a.index}"
        ${selectedCraft.has(a.index) ? "checked" : ""} ${a.valid ? "" : "disabled"}>
      <span class="ca-name">${esc(a.name)}</span>
      <span class="ca-meta">#${a.index} · ${esc(a.region || "—")} · ${esc(a.uid)}</span>
    </label>`).join("");
  box.querySelectorAll(".craft-check").forEach((input) => {
    input.addEventListener("change", () => {
      const idx = Number(input.dataset.index);
      if (input.checked) selectedCraft.add(idx); else selectedCraft.delete(idx);
      $("#craftCount").textContent = selectedCraft.size ? `(${selectedCraft.size})` : "";
    });
  });
}

$("#craftAll").addEventListener("click", () => {
  (state.accounts || []).forEach((a) => { if (a.valid) selectedCraft.add(a.index); });
  renderCraftAccounts();
});
$("#craftNone").addEventListener("click", () => {
  selectedCraft.clear();
  renderCraftAccounts();
});
$("#craftForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const ids = ($("#craftIds").value || "").split(/[\s,]+/).filter(Boolean);
  if (!selectedCraft.size && !ids.length) {
    toast("select an account or enter a manual ID", true);
    return;
  }
  const payload = {
    slots: [...selectedCraft],
    ids,
    search_code: $("#craftCode").value.trim(),
    room_code: $("#craftRoomCode").value.trim(),
    room_name: $("#craftRoomName").value.trim(),
    movement: $("#craftMovement").value,
    minutes: Number($("#craftMinutes").value),
  };
  try {
    await api("/api/craftland", { method: "POST", body: JSON.stringify(payload) });
    toast("craftland session started");
    setView("console");
  } catch (err) { toast(err.message, true); }
});

$("#checkAll").addEventListener("change", (e) => {
  selectedRows.clear();
  if (e.target.checked) {
    (state.accounts || []).forEach((a) => {
      if (a.valid) selectedRows.add(a.index);
    });
  }
  renderAccounts();
});

$("#refreshAccs").addEventListener("click", async () => {
  try {
    const data = await api("/api/accounts");
    state.accounts = data.accounts;
    state.squads = data.squads;
    state.regions = data.regions;
    renderAccounts(); renderSquads(); renderDashboard();
    toast("accounts refreshed");
  } catch (err) { toast(err.message, true); }
});

$("#deleteSel").addEventListener("click", async () => {
  if (!selectedRows.size) return;
  if (!confirm(`Delete ${selectedRows.size} account(s) from accs.txt?`)) return;
  try {
    const data = await api("/api/accounts/delete", {
      method: "POST",
      body: JSON.stringify({ indices: [...selectedRows] }),
    });
    selectedRows.clear();
    state.accounts = data.accounts;
    state.squads = data.squads;
    state.regions = data.regions;
    renderAccounts(); renderSquads(); renderDashboard();
    toast(`deleted ${data.deleted}`);
  } catch (err) { toast(err.message, true); }
});

$("#importToggle").addEventListener("click", () => {
  $("#importBox").classList.toggle("hidden");
  $("#importText").focus();
});
$("#importCancel").addEventListener("click", () => $("#importBox").classList.add("hidden"));
$("#importGo").addEventListener("click", async () => {
  const text = $("#importText").value.trim();
  if (!text) { toast("paste some records first", true); return; }
  try {
    const data = await api("/api/accounts/import", {
      method: "POST",
      body: JSON.stringify({ text }),
    });
    state.accounts = data.accounts;
    state.squads = data.squads;
    state.regions = data.regions;
    $("#importText").value = "";
    $("#importBox").classList.add("hidden");
    renderAccounts(); renderSquads(); renderDashboard();
    toast(`imported ${data.imported}` + (data.skipped.length ? `, skipped ${data.skipped.length}` : ""));
  } catch (err) { toast(err.message, true); }
});

/* ---------------------------------------------------------------- generator */
function renderRegions() {
  const select = $("#genRegion");
  const regions = state.regions_available || ["IND"];
  const current = select.value || "IND";
  select.innerHTML = regions.map((r) => `<option ${r === current ? "selected" : ""}>${esc(r)}</option>`).join("");
  const guest = $("#guestRegion");
  if (guest) {
    const keep = guest.value || "IND";
    guest.innerHTML = regions.map((r) => `<option ${r === keep ? "selected" : ""}>${esc(r)}</option>`).join("");
  }
}

$("#guestForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const uid = $("#guestUid").value.trim();
  const password = $("#guestPass").value;
  const region = $("#guestRegion").value || "IND";
  const log = $("#guestLog");
  const btn = $("#guestAdd");
  log.textContent = `verifying ${uid}…`;
  btn.disabled = true;
  try {
    const data = await api("/api/accounts/add-guest", {
      method: "POST",
      body: JSON.stringify({ uid, password, region }),
    });
    state.accounts = data.accounts;
    state.squads = data.squads;
    state.regions = data.regions;
    renderAccounts(); renderSquads(); renderDashboard();
    $("#guestPass").value = "";
    log.textContent = data.slot
      ? `added ${data.added} → slot ${data.slot}. Tick it in the list or type ${data.slot} in Manual IDs.`
      : `added ${data.added} (${data.accounts.length} accounts total)`;
    toast(`guest ${data.added} added`);
  } catch (err) {
    log.textContent = err.message;
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

$("#genForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const payload = {
    count: Number($("#genCount").value),
    prefix: $("#genPrefix").value.trim(),
    region: $("#genRegion").value,
  };
  try {
    const data = await api("/api/generate", { method: "POST", body: JSON.stringify(payload) });
    toast(`generator started — ${data.count ?? payload.count} account(s)`);
    setView("console");
  } catch (err) { toast(err.message, true); }
});

/* ---------------------------------------------------------------- squads */
function renderSquads() {
  const grid = $("#squadGrid");
  const squads = state.squads || [];
  if (!squads.length) {
    grid.innerHTML = `<div class="card empty">Add accounts first — squads are built automatically in groups of four.</div>`;
    return;
  }
  grid.innerHTML = squads.map((s) => {
    const checked = selectedSquads.has(s.squad);
    return `
      <div class="squad ${checked ? "selected" : ""} ${s.ready ? "" : "notready"}" data-squad="${s.squad}">
        <div class="squad-head">
          <span class="grp">
            <input type="checkbox" class="squad-check" data-squad="${s.squad}" ${checked ? "checked" : ""} ${s.ready ? "" : "disabled"}>
            <b>SQUAD ${String(s.squad).padStart(2, "0")}</b>
          </span>
          <span class="badge ${s.ready ? "ok" : "warn"}">${esc(s.region || "—")}</span>
        </div>
        <div class="members">
          ${s.members.map((m) => `
            <div class="member">
              <b>${esc(m.name)}</b>
              <span>${esc(m.uid || "—")}</span>
            </div>`).join("")}
        </div>
        ${s.issues.length ? `<div class="squad-issue">${esc(s.issues.join(" · "))}</div>` : ""}
      </div>`;
  }).join("");

  grid.querySelectorAll(".squad").forEach((card) => {
    card.addEventListener("click", (e) => {
      if (!card.classList.contains("notready")) {
        const num = Number(card.dataset.squad);
        if (e.target.classList.contains("squad-check")) {
          if (e.target.checked) selectedSquads.add(num); else selectedSquads.delete(num);
        } else {
          if (selectedSquads.has(num)) selectedSquads.delete(num); else selectedSquads.add(num);
        }
        renderSquads();
      }
    });
  });
  renderSquadIssue();
}

function renderSquadIssue() {
  const ready = (state.squads || []).filter((s) => s.ready).length;
  $("#squadIssue").textContent = ready
    ? `${ready} ready squad(s) detected in accs.txt.`
    : "No ready squads — each needs 2-4 same-region accounts with unique identity.";
}

$("#selectAllSquads").addEventListener("click", () => {
  (state.squads || []).forEach((s) => { if (s.ready) selectedSquads.add(s.squad); });
  renderSquads();
});
$("#selectNoneSquads").addEventListener("click", () => {
  selectedSquads.clear();
  renderSquads();
});

$("#startBtn").addEventListener("click", async () => {
  const rounds = Number($("#rounds").value);
  const squads = [...selectedSquads];
  if (!squads.length) { toast("select at least one squad", true); return; }
  try {
    await api("/api/run", {
      method: "POST",
      body: JSON.stringify({ rounds, squads }),
    });
    toast("match runner started");
    setView("console");
  } catch (err) { toast(err.message, true); }
});

$("#stopBtn").addEventListener("click", async () => {
  try {
    await api("/api/stop", { method: "POST", body: "{}" });
    toast("stop requested");
  } catch (err) { toast(err.message, true); }
});

$("#installDepsBtn").addEventListener("click", async () => {
  try {
    await api("/api/install-deps", { method: "POST", body: "{}" });
    toast("pip install started");
    setView("console");
  } catch (err) { toast(err.message, true); }
});

/* ---------------------------------------------------------------- logs */
const consoleEl = $("#console");
let autoScroll = true;

$("#autoscroll").addEventListener("change", (e) => {
  autoScroll = e.target.checked;
  if (autoScroll) scrollConsole(true);
});

function scrollConsole(force) {
  if (autoScroll || force) consoleEl.scrollTop = consoleEl.scrollHeight;
}

function lineClass(source, text) {
  const t = text.toLowerCase();
  if (/error|failed|exception|traceback|denied|invalid|timeout/.test(t)) return "err";
  if (/warn|missing|skipped|retry|requeue|fallback/.test(t)) return "warn";
  if (/completed|success|finished|generated|ok\b/.test(t)) return "ok";
  if (/^\s*\[?login|checking|starting|round /.test(t)) return "dim";
  return "";
}

function appendLog(entry) {
  const text = entry.line ?? "";
  if (state.filter && !text.toLowerCase().includes(state.filter)) return;

  const span = document.createElement("span");
  span.className = `ln src-${entry.source} ${lineClass(entry.source, text)}`;
  span.dataset.text = text.toLowerCase();
  span.innerHTML = `<span class="ts">${fmtTime(entry.ts || Date.now() / 1000)}</span><span class="src">${esc(entry.source || "sys")}</span>`;

  const body = document.createElement("span");
  body.textContent = text;
  span.appendChild(body);

  const stick = consoleEl.scrollHeight - consoleEl.scrollTop - consoleEl.clientHeight < 60;
  consoleEl.appendChild(span);
  while (consoleEl.childElementCount > MAX_LOG_LINES) consoleEl.firstElementChild.remove();
  if (stick) scrollConsole(true);

  if (entry.source === "generate") appendTo($("#genLog"), span.cloneNode(true), 400);
  if (["matches", "generate", "deps", "craftland"].includes(entry.source)) appendTo($("#miniLog"), span.cloneNode(true), 30);
}

function appendTo(el, node, max) {
  const wasEmpty = el.textContent.includes("waiting") || el.textContent.includes("appears here");
  if (wasEmpty) el.textContent = "";
  el.appendChild(node);
  while (el.childElementCount > max) el.firstElementChild.remove();
  el.scrollTop = el.scrollHeight;
}

$("#logFilter").addEventListener("input", (e) => {
  state.filter = e.target.value.trim().toLowerCase();
  consoleEl.querySelectorAll(".ln").forEach((ln) => {
    ln.style.display = (!state.filter || ln.dataset.text.includes(state.filter)) ? "" : "none";
  });
});

$("#clearLog").addEventListener("click", () => {
  consoleEl.textContent = "";
  $("#miniLog").textContent = "waiting for events…";
  $("#genLog").textContent = "generator output appears here…";
});

/* ---------------------------------------------------------------- stream */
function connectStream() {
  const src = new EventSource("/api/stream");
  src.onopen = () => {
    $("#connState").textContent = "live";
    $("#connState").className = "conn on";
  };
  src.onerror = () => {
    $("#connState").textContent = "reconnecting…";
    $("#connState").className = "conn off";
  };
  src.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    if (msg.type === "hello") {
      state.job = msg.job;
      state.version = msg.version || state.version;
      if (msg.tracker) state.tracker = msg.tracker;
      applyAccounts(msg.accounts);
      if (msg.deps) { state.deps = msg.deps; }
      renderStatus(); renderDashboard();
    } else if (msg.type === "log") {
      appendLog(msg);
    } else if (msg.type === "job") {
      state.job = msg.job;
      renderStatus();
      if (!msg.job.running) setTimeout(refreshState, 900);
    } else if (msg.type === "accounts") {
      applyAccounts(msg.accounts);
      renderAccounts(); renderSquads(); renderDashboard();
    } else if (msg.type === "tracker") {
      state.tracker = msg.tracker;
      renderTracker();
    }
  };
}

function applyAccounts(payload) {
  if (!payload) return;
  state.accounts = payload.accounts || [];
  state.squads = payload.squads || [];
  state.regions = payload.regions || [];
}

async function refreshState() {
  try {
    const data = await api("/api/state");
    Object.assign(state, {
      accounts: data.accounts, squads: data.squads, regions: data.regions,
      deps: data.deps, job: data.job, version: data.version,
      regions_available: data.regions_available,
      tracker: data.tracker || state.tracker,
    });
    renderDashboard(); renderAccounts(); renderSquads(); renderStatus(); renderRegions();
  } catch (err) {
    /* keep quiet, stream will recover */
  }
}

/* ---------------------------------------------------------------- boot */
(async function boot() {
  await refreshState();
  (state.squads || []).forEach((s) => { if (s.ready) selectedSquads.add(s.squad); });
  renderSquads();
  renderAccounts();
  renderRegions();
  renderStatus();
  renderDashboard();
  renderTracker();
  setInterval(() => {
    if ((state.tracker?.live || []).length) renderTracker();
  }, 1000);
  connectStream();
})();
