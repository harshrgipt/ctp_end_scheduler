// ===================================================================
// JK Tyre Scheduler — Dashboard JS
// ===================================================================
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

// ---------- Boot ----------
window.addEventListener("DOMContentLoaded", async () => {
  await checkHealth();
  await loadFilters();
  await loadPlan();
  $("#btn-refresh").addEventListener("click", loadPlan);
  $("#btn-reset").addEventListener("click", () => {
    $("#f-sku").value = "";
    $("#f-shift").value = "";
    $("#f-from").value = "";
    $("#f-to").value = "";
    loadPlan();
  });
  $("#btn-generate").addEventListener("click", startPipeline);
  openProgressSocket();
});

// ---------- Health ----------
async function checkHealth() {
  try {
    const res = await fetch("/api/health");
    const j = await res.json();
    $("#health-pill").textContent = j.ok ? "ENGINE: ONLINE" : "ENGINE: DEGRADED";
    $("#health-pill").style.color = j.ok ? "#4ade80" : "#ff4d4d";
    $("#datasource-pill").textContent = `DATA SOURCE: ${j.data_source.toUpperCase()}`;
  } catch (e) {
    $("#health-pill").textContent = "ENGINE: OFFLINE";
    $("#health-pill").style.color = "#ff4d4d";
  }
}

// ---------- Filters ----------
async function loadFilters() {
  try {
    const res = await fetch("/api/plan/filters");
    const j = await res.json();
    const skuList = $("#sku-list");
    j.skus.forEach((s) => {
      const o = document.createElement("option");
      o.value = s;
      skuList.appendChild(o);
    });
    const shift = $("#f-shift");
    j.shifts.forEach((s) => {
      const o = document.createElement("option");
      o.value = s;
      o.textContent = s;
      shift.appendChild(o);
    });
    if (j.date_min) $("#f-from").min = j.date_min;
    if (j.date_max) $("#f-to").max = j.date_max;
    if (j.date_min) $("#f-from").value = j.date_min;
    if (j.date_max) $("#f-to").value = j.date_max;
  } catch (e) {
    console.error("filters", e);
  }
}

// ---------- Plan table ----------
function fmt(n) {
  if (n === undefined || n === null || n === "") return "—";
  return Number(n).toLocaleString();
}
async function loadPlan() {
  const sku   = $("#f-sku").value.trim();
  const shift = $("#f-shift").value;
  const df    = $("#f-from").value;
  const dt    = $("#f-to").value;
  const params = new URLSearchParams();
  if (sku)   params.set("sku", sku);
  if (shift) params.set("shift", shift);
  if (df)    params.set("date_from", df);
  if (dt)    params.set("date_to", dt);
  params.set("limit", "100000");   // show full plan; scroll handles display

  $("#plan-table tbody").innerHTML =
    '<tr><td colspan="7" class="empty">Loading plan…</td></tr>';
  try {
    const res = await fetch("/api/plan?" + params.toString());
    const j = await res.json();

    $("#m-skus").textContent  = fmt(j.meta.distinct_skus);
    $("#m-tyres").textContent = fmt(j.meta.total_qty);
    $("#m-rows").textContent  = fmt(j.meta.total_rows);
    $("#m-range").textContent = (j.meta.date_min && j.meta.date_max)
      ? `${j.meta.date_min} → ${j.meta.date_max}` : "—";

    const tbody = $("#plan-table tbody");
    tbody.innerHTML = "";
    if (!j.rows.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="empty">No rows match filters.</td></tr>';
      return;
    }
    const frag = document.createDocumentFragment();
    j.rows.forEach((r) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${r.date ?? ""}</td>
        <td>${r.shift ?? ""}</td>
        <td>${r.skuCode ?? ""}</td>
        <td>${(r.skuDescription ?? "").substring(0, 60)}</td>
        <td class="right">${fmt(r.qty)}</td>
        <td>${r.startTime ?? ""}</td>
        <td>${r.endTime ?? ""}</td>`;
      frag.appendChild(tr);
    });
    tbody.appendChild(frag);
  } catch (e) {
    $("#plan-table tbody").innerHTML =
      '<tr><td colspan="7" class="empty">Failed to load plan.</td></tr>';
  }
}

// ---------- Pipeline ----------
function renderPhaseList(phases) {
  const ul = $("#phase-list");
  ul.innerHTML = "";
  phases.forEach((p) => {
    const li = document.createElement("li");
    li.className = "phase";
    li.dataset.state = "pending";
    li.dataset.phase = p.id;
    li.innerHTML = `
      <span class="phase-status-icon">•</span>
      <span class="phase-name"><span class="phase-id">${p.id}</span>${p.label}</span>
      <span class="phase-elapsed">—</span>`;
    ul.appendChild(li);
  });
}

function setPhaseState(phaseId, state, elapsed) {
  const el = $(`.phase[data-phase="${phaseId}"]`);
  if (el) {
    el.dataset.state = state;
    const icon = {
      "pending": "•",
      "running": "↻",
      "done":    "✓",
      "failed":  "✕",
      "skipped": "-",
    }[state] || "?";
    const iconEl = el.querySelector(".phase-status-icon");
    if (iconEl) iconEl.textContent = icon;
    if (elapsed !== undefined) {
      const elapsedEl = el.querySelector(".phase-elapsed");
      if (elapsedEl) elapsedEl.textContent = elapsed + "s";
    }
  }
  // Update the simple progress headline subtitle whenever a phase starts.
  if (state === "running") {
    const sub = $("#progress-sub");
    if (sub) sub.textContent = "Working… (this may take several minutes)";
  }
}

async function startPipeline() {
  const btn = $("#btn-generate");
  btn.disabled = true;
  btn.querySelector("span").textContent = "STARTING…";
  try {
    const res = await fetch("/api/generate", { method: "POST" });
    if (!res.ok) {
      const e = await res.json().catch(() => ({ detail: "Failed" }));
      alert("Failed to start: " + (e.detail || res.statusText));
      btn.disabled = false;
      btn.querySelector("span").textContent = "GENERATE END-TO-END SCHEDULE";
      return;
    }
    const j = await res.json();
    renderPhaseList(j.phases);
    $("#progress-card").style.display = "";
    $("#download-card").style.display = "none";
    $("#log-output").textContent = "";
    $("#overall-status").className = "card-status running";
    $("#overall-status").textContent = "Running";
    btn.querySelector("span").textContent = "RUNNING…";
  } catch (e) {
    alert("Error: " + e.message);
    btn.disabled = false;
    btn.querySelector("span").textContent = "GENERATE END-TO-END SCHEDULE";
  }
}

function onPipelineEnd(code) {
  const btn = $("#btn-generate");
  btn.disabled = false;
  btn.querySelector("span").textContent = "GENERATE END-TO-END SCHEDULE";
  const st = $("#overall-status");
  const title = $("#progress-title");
  const sub   = $("#progress-sub");
  if (code === 0) {
    st.className = "card-status success";
    st.textContent = "Completed";
    if (title) title.textContent = "Schedule Generated";
    if (sub)   sub.textContent   = "Your floor schedule is ready to download below.";
    $("#download-card").style.display = "";
  } else {
    st.className = "card-status failed";
    st.textContent = "Failed";
    if (title) title.textContent = "Generation Failed";
    if (sub)   sub.textContent   = "Please contact your plant scheduling administrator.";
  }
}

// ---------- WebSocket ----------
function openProgressSocket() {
  const wsProto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${wsProto}://${location.host}/ws/progress`);
  const logEl = $("#log-output");
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    const kind = msg.kind, p = msg.payload;
    if (kind === "state") {
      // Initial state on reconnect — render if running
      if (p && p.running) {
        const phases = Object.keys(p.phase_status).map((id) => ({
          id, label: id
        }));
        renderPhaseList(phases);
        for (const [id, st] of Object.entries(p.phase_status)) {
          setPhaseState(id, st, p.phase_elapsed[id]);
        }
        $("#progress-card").style.display = "";
        $("#btn-generate").disabled = true;
        $("#btn-generate").querySelector("span").textContent = "RUNNING…";
        $("#overall-status").className = "card-status running";
        $("#overall-status").textContent = "Running";
      }
    } else if (kind === "pipeline_start") {
      $("#log-output").textContent = "";
    } else if (kind === "phase_start") {
      setPhaseState(p.phase, "running");
    } else if (kind === "phase_done") {
      setPhaseState(p.phase, "done", p.elapsed);
    } else if (kind === "phase_failed") {
      setPhaseState(p.phase, "failed", p.elapsed);
    } else if (kind === "phase_skip") {
      setPhaseState(p.phase, "skipped");
    } else if (kind === "log") {
      logEl.textContent += `[${p.phase}] ${p.line}\n`;
      logEl.scrollTop = logEl.scrollHeight;
    } else if (kind === "pipeline_end") {
      onPipelineEnd(p.code);
    } else if (kind === "error") {
      logEl.textContent += `\n[ERROR] ${p.message}\n`;
      onPipelineEnd(-1);
    }
  };
  ws.onclose = () => setTimeout(openProgressSocket, 1500);
  ws.onerror = () => {};
}

// ---------- Polling fallback ----------
// Some networks / reverse proxies drop WebSocket connections silently.
// Poll /api/status every 2 s while the pipeline is running so progress
// updates even when the WS is dead.
let _lastLogIndex = 0;
async function pollStatus() {
  try {
    const r = await fetch("/api/status");
    if (!r.ok) return;
    const s = await r.json();
    if (s.running) {
      const phases = Object.keys(s.phase_status).map((id) => ({ id, label: id }));
      if (!document.querySelector("#phase-list").childElementCount) renderPhaseList(phases);
      for (const [id, st] of Object.entries(s.phase_status)) {
        setPhaseState(id, st, s.phase_elapsed[id]);
      }
      document.querySelector("#progress-card").style.display = "";
      const btn = document.querySelector("#btn-generate");
      btn.disabled = true;
      btn.querySelector("span").textContent = "RUNNING…";
      const st = document.querySelector("#overall-status");
      st.className = "card-status running";
      st.textContent = "Running";
      const logEl = document.querySelector("#log-output");
      if (logEl && Array.isArray(s.log_lines) && s.log_lines.length > _lastLogIndex) {
        const newLines = s.log_lines.slice(_lastLogIndex);
        logEl.textContent += newLines.join("\n") + "\n";
        logEl.scrollTop = logEl.scrollHeight;
        _lastLogIndex = s.log_lines.length;
      }
    } else if (s.finished_at && document.querySelector("#download-card").style.display === "none") {
      for (const [id, stt] of Object.entries(s.phase_status || {})) {
        setPhaseState(id, stt, s.phase_elapsed[id]);
      }
      onPipelineEnd(s.result_code ?? 0);
    }
  } catch (_) { /* ignore transient errors */ }
}
setInterval(pollStatus, 2000);
