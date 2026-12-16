"use strict";
/* Oracle Studio: the Agent, in the Assistant panel beside the GA (Chat | Agent). Talks to /api/agent/* in
   oracle/studio/server.py. Uses Studio's own helpers from app.js ($, $$, esc, api, toast, S, setSnap, setStep,
   renderGA, renderSide); the engineer can watch the agent's work in every Studio step, or take over at any time. */

(function () {
  const AG = { mode: "chat", autonomy: "ask", run: "live", data: null, timer: null, open: new Set(), shownQ: null,
               changes: -1, seen: false };
  try { if (localStorage.getItem("oracle.assist") === "agent") AG.mode = "agent"; } catch (e) { /* private window */ }

  const LIVE = (r) => r && (r.state === "running" || r.state === "waiting");
  window.agentBusy = () => LIVE(AG.data);                     // app.js pauses the chat while the agent works

  // --- Chat | Agent -------------------------------------------------------------------------------------------------

  function setMode(mode) {
    AG.mode = mode;
    try { localStorage.setItem("oracle.assist", mode); } catch (e) { /* this session only */ }
    $$("#assistMode button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === mode)));
    $("#assistChat").hidden = mode !== "chat";
    $("#assistAgent").hidden = mode !== "agent";
    if (mode === "agent") { renderSetup(); tick(); }
  }
  window.showAgent = () => { if (window.setTab) setTab("assistant"); setMode("agent"); };

  function seg(id, key) {
    $("#" + id).addEventListener("click", (e) => {
      const b = e.target.closest("button[data-v]"); if (!b || b.disabled) return;
      AG[key] = b.dataset.v;
      $$("#" + id + " button").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
    });
  }

  function renderSetup() {
    const noKey = S.status && !S.status.ai;
    const live = $('#agMode [data-v="live"]');
    live.disabled = !!noKey;
    if (noKey && AG.run === "live") {
      AG.run = "demo";
      $$("#agMode button").forEach((x) => x.setAttribute("aria-checked", String(x.dataset.v === "demo")));
    }
    $("#agModeNote").hidden = !noKey;
    $("#agModeNote").textContent = noKey ? "No Anthropic API key is set, so only the free demo can run." : "";
    $("#agGo").disabled = !S.snap;
  }

  async function start() {
    $("#agGo").disabled = true;
    try {
      const run = await api("POST", "/api/agent/start", { brief: $("#agBrief").value, autonomy: AG.autonomy, demo: AG.run === "demo" });
      AG.changes = -1; AG.open.clear(); AG.shownQ = null;
      show(run); poll();
    } catch (e) { toast(e.message, true); $("#agGo").disabled = false; }
  }

  // --- a run --------------------------------------------------------------------------------------------------------

  const STATE = { running: "Working", waiting: "Waiting for you", done: "Finished", error: "Stopped by an error", stopped: "Stopped" };

  function show(run) {
    AG.data = run;
    const live = LIVE(run);
    $("#agLiveDot").hidden = !live;
    if (!run) { $("#agSetup").hidden = false; $("#agRun").hidden = true; $("#agAsk").hidden = true; renderSetup(); return; }
    $("#agSetup").hidden = true; $("#agRun").hidden = false;
    const st = $("#agState"); st.className = "ag-state " + run.state;
    st.innerHTML = `<i></i>${esc(STATE[run.state] || run.state)}`;
    $("#agDemo").hidden = !run.demo;
    $("#agMeter").textContent = (run.demo ? "Free" : `$${(run.cost_usd || 0).toFixed(2)} of $${(run.cap_usd || 0).toFixed(0)}`) + " · " + fmtTime(run.elapsed);
    $("#agStop").hidden = !live;
    $("#agRunBrief").textContent = run.brief ? "Brief: " + run.brief : "No brief: designing what the drawing shows";
    timeline(run.events || []);
    question(run);
    $("#agDone").hidden = live;
    if (!live && run.report) {
      const a = $("#agReportLink");
      if (a.dataset.for !== run.id) {
        if (a.href && a.href.startsWith("blob:")) URL.revokeObjectURL(a.href);
        a.href = URL.createObjectURL(new Blob([run.report], { type: "text/markdown" }));
        a.download = ((S.snap && S.snap.file) || "oracle").replace(/\.[^.]+$/, "") + " - agent report.md";
        a.dataset.for = run.id;
      }
      a.hidden = false;
    } else $("#agReportLink").hidden = true;
    if (window.renderChat && S.tab === "assistant") renderChat();      // the chat's send button follows the agent
    refreshStudio(run);
  }

  /* What the agent changes, Studio shows: the GA after each change, the other steps when the engineer opens them. */
  async function refreshStudio(run) {
    const n = (run.events || []).filter((e) => e.changed && e.status === "done").length;
    if (n === AG.changes) return;
    const first = AG.changes < 0;
    AG.changes = n;
    if (first && !LIVE(run)) return;
    try {
      setSnap(await api("GET", "/api/project"));
      if (S.step === "ga") { S.dismissEmpty = S.snap.has_ga ? S.dismissEmpty : true; await renderGA(false); }
      else updateSteps();
    } catch (e) { /* the next change refreshes it */ }
  }

  function timeline(events) {
    const box = $("#agTimeline");
    const pane = $("#assistAgent");
    const atEnd = pane.scrollTop + pane.clientHeight > pane.scrollHeight - 80;
    box.innerHTML = "";
    events.forEach((e) => {
      const li = document.createElement("li");
      if (e.t === "thinking") {
        li.className = "ev think";
        const first = e.text.trim().split("\n")[0];
        li.innerHTML = `<details${AG.open.has(e.n) ? " open" : ""}><summary>${esc(first.length > 80 ? first.slice(0, 80) + "…" : first)}</summary><div class="clip">${esc(e.text.trim())}</div></details>`;
        li.querySelector("details").ontoggle = (ev) => { ev.target.open ? AG.open.add(e.n) : AG.open.delete(e.n); };
      } else if (e.t === "text") {
        li.className = "ev say"; li.textContent = e.text.trim();
      } else if (e.t === "tool") {
        li.className = "ev tool " + e.status;
        const sub = e.status === "running" && (e.stage || e.detail) ? `<div class="sub">${esc([e.stage, e.detail].filter(Boolean).join(" · "))}</div>` : "";
        const res = e.result && e.status !== "running" ? `<div class="res">${esc(e.result)}</div>` : "";
        const look = e.name === "look_at_level" && e.status === "done" ? `<button class="btn link small" data-level="${esc((e.input || {}).level)}">Show in Studio</button>` : "";
        li.innerHTML = `<div class="hd"><span class="ic"></span><span>${esc(e.label + describe(e))}</span></div>${sub}${res}${look}`;
      } else if (e.t === "question") {
        li.className = "ev ask";
        li.innerHTML = `<div class="hd"><span class="ic">?</span><span>${esc(e.question)}</span></div>` +
          (e.answer != null ? `<div class="ans${e.default ? " dflt" : ""}">${e.default ? "Default taken: " : "You: "}${esc(e.answer)}</div>`
                            : `<div class="sub">Waiting for your answer</div>`);
      } else if (e.t === "report") {
        li.className = "ev report"; li.innerHTML = markdown(e.text);
      } else if (e.t === "error") {
        li.className = "ev err"; li.textContent = e.text;
      } else {
        li.className = "ev say"; li.textContent = e.text || "";
      }
      box.append(li);
    });
    $$("[data-level]", box).forEach((b) => b.onclick = () => showLevel(b.dataset.level));
    if (atEnd) pane.scrollTop = pane.scrollHeight;
  }

  function showLevel(level) {
    const k = ((S.snap && S.snap.levels) || []).findIndex((l) => l.plan_id === level || l.name === level);
    if (k >= 0) S.level = k;
    if (S.step !== "ga") setStep("ga"); else renderGA(true);
    if (window.matchMedia("(max-width: 700px)").matches) $("#canvasWrap").scrollIntoView({ behavior: "smooth" });
  }

  function describe(e) {
    const i = e.input || {};
    if (e.name === "look_at_level" || (e.name === "get_checks" && i.level)) return ": " + i.level;
    if (e.name === "set_design_code") return ": " + i.code;
    if (e.name === "revise_ga") return ": “" + i.instruction + "”";
    if (e.name === "edit_ga") return ": " + String(i.op || "").replace("_", " ") + " " + i.at + (i.to ? "–" + i.to : "") + " (" + i.level + ")";
    if (e.name === "answer_design_question") return ": " + i.choice;
    return "";
  }

  function question(run) {
    const q = run.state === "waiting" ? run.question : null;
    const box = $("#agAsk");
    if (!q) { box.hidden = true; AG.shownQ = null; return; }
    if (AG.shownQ === q.n) return;
    AG.shownQ = q.n;
    $("#agAskQ").textContent = q.question;
    $("#agAskWhy").textContent = q.why || "";
    $("#agOptions").innerHTML = (q.options || []).map((o, k) =>
      `<button type="button" class="ag-opt${k === 0 ? " rec" : ""}" data-k="${k}"><b>${esc(o.label)}</b>${o.detail ? `<span>${esc(o.detail)}</span>` : ""}</button>`).join("");
    $$("#agOptions button").forEach((b) => b.onclick = () => answer(q.options[+b.dataset.k].label));
    $("#agOwnText").value = "";
    box.hidden = false;
    if (AG.mode !== "agent" || S.step !== "ga" || S.tab !== "assistant") toast("The Oracle Agent is asking you something: open the GA step, Assistant, Agent.");
    else box.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  async function answer(text) {
    if (!String(text).trim()) return;
    $("#agAsk").hidden = true;
    try { await api("POST", "/api/agent/answer", { text }); }
    catch (e) { toast(e.message, true); $("#agAsk").hidden = false; }
    tick();
  }

  function poll() { clearTimeout(AG.timer); AG.timer = setTimeout(tick, document.hidden ? 4000 : 1200); }
  async function tick() {
    if (!S.snap) return;
    try {
      const v = AG.data && AG.data.version != null && LIVE(AG.data) ? AG.data.version : -1;
      const a = await api("GET", "/api/agent?since=" + v);
      if (!a.unchanged) show(a.run || null);
      if (a.unchanged || LIVE(a.run)) poll();
    } catch (e) { if (LIVE(AG.data)) poll(); }
  }
  window.agentRefresh = () => { AG.data = null; AG.changes = -1; tick(); };   // a drawing was opened
  document.addEventListener("visibilitychange", () => { if (!document.hidden && LIVE(AG.data)) tick(); });

  // --- the report: a small Markdown renderer (headings, lists, bold, italics, code, quotes; text escaped first) ------

  function markdown(src) {
    const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*(?!\s)(.+?)\*/g, "$1<i>$2</i>").replace(/`(.+?)`/g, "<code>$1</code>");
    const out = []; let list = null, tag = "ul";
    (src || "").split(/\r?\n/).forEach((line) => {
      const ul = line.match(/^\s*[-*•]\s+(.*)$/), ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      const m = ul || ol;
      if (m) { if (!list) { list = []; tag = ol ? "ol" : "ul"; } list.push("<li>" + inline(m[1]) + "</li>"); return; }
      if (list) { out.push(`<${tag}>${list.join("")}</${tag}>`); list = null; }
      const h = line.match(/^(#{1,4})\s+(.*)$/), q = line.match(/^>\s?(.*)$/);
      if (h) out.push("<h4>" + inline(h[2]) + "</h4>");
      else if (q) out.push("<blockquote>" + inline(q[1]) + "</blockquote>");
      else if (line.trim()) out.push("<p>" + inline(line) + "</p>");
    });
    if (list) out.push(`<${tag}>${list.join("")}</${tag}>`);
    return out.join("");
  }

  // --- wiring -------------------------------------------------------------------------------------------------------

  function bind() {
    $$("#assistMode button").forEach((b) => b.onclick = () => setMode(b.dataset.mode));
    seg("agAutonomy", "autonomy");
    seg("agMode", "run");
    $("#agChips").addEventListener("click", (e) => {
      const b = e.target.closest("button[data-add]"); if (!b) return;
      const t = $("#agBrief"); t.value = (t.value.trim() + " " + b.dataset.add).trim(); t.focus();
    });
    $("#agGo").onclick = start;
    $("#agStop").onclick = async () => {
      if (!confirm("Stop the agent? The project stays as it is now, and you can carry on in Studio.")) return;
      try { await api("POST", "/api/agent/stop"); } catch (e) { toast(e.message, true); }
      tick();
    };
    $("#agAgain").onclick = () => { AG.data = null; show(null); };
    $$("#agDone [data-step]").forEach((b) => b.onclick = () => setStep(b.dataset.step));
    $("#agOwn").onsubmit = (e) => { e.preventDefault(); answer($("#agOwnText").value); };
    const own = $("#agentOwnBtn");
    if (own) own.onclick = () => { S.dismissEmpty = true; updateEmpty(); showAgent(); $("#agBrief").focus(); };
    setMode(AG.mode);
    // once Studio has a project open, pick up a run in progress (or the last one saved)
    const wait = setInterval(() => { if (S.snap) { clearInterval(wait); tick(); } }, 500);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", bind); else bind();
})();
