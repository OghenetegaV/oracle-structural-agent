"use strict";
/* Oracle Studio: the browser side. Talks to oracle/studio/server.py. No build step, no framework. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const NS = "http://www.w3.org/2000/svg";
const esc = (t) => String(t ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const S = {
  status: null, snap: null, step: "home", level: 0, tool: "select", sel: null,
  drawings: {}, sheet: null, view: { s: 1, tx: 0, ty: 0 }, fitted: {},
  layers: { arch: true, rooms: true, grid: true, dims: true, flow: true, slabs: true, beams: true, cols: true, labels: true, ghost: true, issues: true, loads: false },
  job: null, tab: "assistant", dismissEmpty: false, drag: null, hover: null,
  osnap: (() => { try { return localStorage.getItem("oracle.osnap") !== "0"; } catch { return true; } })(),
};

/* ------------------------------------------------------------------ server */

async function api(method, url, body, raw) {
  const opt = { method, headers: {} };
  if (raw) { opt.body = raw; }
  else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
  const r = await fetch(url, opt);
  const text = await r.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!r.ok) throw new Error((data && data.detail) || text || r.statusText);
  return data;
}

async function runJob(start, { overlay = true, onProgress } = {}) {
  const { job } = await start;
  S.job = { id: job, stage: "Starting", detail: "", elapsed: 0 };
  if (overlay) showBusy("Starting…", "");
  try {
    for (;;) {
      await sleep(650);
      const j = await api("GET", `/api/job/${job}`);
      S.job = j;
      if (overlay) showBusy(j.stage, typeof j.detail === "string" ? j.detail : "");
      if (onProgress) onProgress(j);
      if (j.state === "done") return j.result;
      if (j.state === "error") throw new Error(j.error);
    }
  } finally {
    S.job = null;
    if (overlay) hideBusy();
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function showBusy(stage, detail) {
  $("#busy").hidden = false;
  $("#busyStage").textContent = stage;
  $("#busyDetail").textContent = detail || "";
}
function hideBusy() { $("#busy").hidden = true; }

function toast(msg, err) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : "");
  t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), err ? 7000 : 3200);
}

function setSnap(snap) {
  if (!snap) return;
  S.snap = snap;
  if (S.level >= (snap.levels || []).length) S.level = 0;
  $("#fileName").textContent = snap.file || "";
  $("#undoBtn").disabled = !snap.can_undo;
  $("#redoBtn").disabled = !snap.can_redo;
  const t = new Date();
  $("#savedState").textContent = `Saved ${t.getHours()}:${String(t.getMinutes()).padStart(2, "0")}`;
  if (S.sel && !findSel(S.sel)) S.sel = null;
  updateSteps();
}

/* ------------------------------------------------------------------ steps */

function updateSteps() {
  const has = !!S.snap, lv = has && S.snap.levels.length > 0, ga = has && S.snap.has_ga;
  const order = ["home", "plans", "ga", "model", "design", "details", "export"];
  $$("#steps button").forEach((b) => {
    const st = b.dataset.step;
    b.classList.toggle("active", st === S.step);
    b.disabled = (st === "plans" && !has) || (st === "ga" && !lv) || ((st === "export" || st === "design" || st === "details" || st === "model") && !ga);
    b.classList.toggle("done", order.indexOf(st) < order.indexOf(S.step) && !b.disabled);
  });
}

function setStep(step) {
  if (window.hideFull) hideFull();                          // a full-screen view belongs to its own step
  S.step = step;
  if (location.hash !== "#" + step) history.replaceState(null, "", "#" + step);
  $$(".screen").forEach((s) => s.classList.toggle("active", s.id === `screen-${step}`));
  updateSteps();
  if (step !== "model" && window.stop3D) window.stop3D();
  if (step === "model") { if (window.render3D) window.render3D(); else setTimeout(() => window.render3D && window.render3D(), 300); }
  if (step === "home") renderHome();
  if (step === "plans") renderPlans();
  if (step === "ga") renderGA(true);
  if (step === "design") renderDesign();
  if (step === "details") renderDrawings();
  if (step === "export") renderExport();
}

/* ------------------------------------------------------------------ home */

async function refreshStatus() {
  S.status = await api("GET", "/api/status");
  checkStale();
  const dot = $("#aiDot");
  dot.className = "ai-dot " + (S.status.ai ? "on" : "off");
  dot.title = S.status.ai ? `Claude is connected (${S.status.model})` : "No Anthropic API key: add ANTHROPIC_API_KEY to the .env file to use Claude";
}

/* A Studio started before its code was updated serves the new page with the old server: say so, and offer
   a restart (an old enough server cannot restart itself; then the user closes its window and relaunches). */
function checkStale() {
  const st = S.status || {};
  const stale = !st.build || (st.current && st.build !== st.current);
  $("#staleBanner").hidden = !stale;
  if (stale && !st.build) {
    $("#staleText").textContent = "This Oracle Studio was started before its latest update, so newer steps (such as Design) will not work. Close the black Oracle Studio window and double-click Launch Oracle.bat.";
  }
}

async function restartStudio() {
  const btn = $("#restartBtn");
  btn.disabled = true;
  try { await api("POST", "/api/restart"); }
  catch (e) {
    btn.disabled = false;
    toast("This Studio is too old to restart itself. Close the black Oracle Studio window and double-click Launch Oracle.bat.", true);
    return;
  }
  showBusy("Restarting Oracle Studio…", "A new Studio window opens; this page reloads when it is ready.");
  for (let k = 0; k < 60; k++) {
    await sleep(1000);
    try {
      const st = await (await fetch("/api/status", { cache: "no-store" })).json();
      if (st.build && st.build === st.current) { location.reload(); return; }
    } catch { /* still restarting */ }
  }
  hideBusy();
  toast("Studio did not come back. Double-click Launch Oracle.bat.", true);
}

function renderHome() {
  const hosted = !!(S.status && S.status.hosted);
  $("#connectCard").hidden = !S.status || S.status.ai || hosted;    // online, the key is the server's
  $("#fileInput").accept = hosted ? ".dxf" : ".dwg,.dxf";
  $("#dropzone strong").textContent = hosted ? "Drop a .dxf here" : "Drop a .dwg or .dxf here";
  const samples = (S.status && S.status.samples) || [];
  let box = $("#sampleList");
  if (samples.length && !box) {
    box = document.createElement("div");
    box.className = "recent samples";
    box.innerHTML = `<h2>Try a sample</h2><div id="sampleList" class="recent-list"></div>`;
    $(".recent").before(box);
    box = $("#sampleList");
  }
  if (box) box.innerHTML = samples.map((d, k) => `
      <button class="recent-item" data-s="${k}">
        <span class="ic">DXF</span>
        <span style="min-width:0"><div class="nm">${esc(d.name)}</div><div class="meta">Sample drawing</div></span>
        <span class="go">Open →</span>
      </button>`).join("");
  if (box) $$("[data-s]", box).forEach((b) => b.onclick = () => openDrawing(samples[+b.dataset.s].name));
  const list = $("#recentList");
  const ds = (S.status && S.status.drawings) || [];
  if (!ds.length) { list.innerHTML = hosted ? `<p class="muted">No drawings yet. Drop a DXF above, or open a sample. Your drawings are kept for ${S.status.keep_days || 7} days after your last visit.</p>`
                                            : `<p class="muted">No drawings yet. Drop one above; it is kept in <code>input_dwgs/uploads</code>.</p>`; return; }
  list.innerHTML = ds.map((d, k) => `
    <div class="recent-row" data-k="${k}">
      <button class="recent-item" data-k="${k}">
        <span class="ic">${esc(d.name.split(".").pop().toUpperCase())}</span>
        <span style="min-width:0"><div class="nm">${esc(d.name)}${d.has_project ? '<span class="pill">GA in progress</span>' : ""}</div>
        <div class="meta">${d.size_mb} MB</div></span>
        <span class="go">${d.has_project ? "Continue" : "Open"} →</span>
      </button>
      <button class="recent-del" data-k="${k}" title="Delete this project" aria-label="Delete ${esc(d.name)}"><svg viewBox="0 0 24 24"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg></button>
    </div>`).join("");
  $$(".recent-item", list).forEach((b) => b.onclick = () => openDrawing(ds[+b.dataset.k].path));
  $$(".recent-del", list).forEach((b) => b.onclick = () => askDelete(b.closest(".recent-row"), ds[+b.dataset.k]));
}

/* Delete a project: Studio's work on a drawing, and the drawing file too if the engineer wants. */
function askDelete(row, d) {
  $$(".recent-confirm").forEach((c) => c.remove());
  const box = document.createElement("div");
  box.className = "recent-confirm";
  box.innerHTML = `<div><b>Delete ${esc(d.name)}?</b>
      <div class="small muted">${d.has_project ? "The GA, design, STAAD files, detail drawings and exports Studio made for it are removed. This cannot be undone." : "Studio has no work saved for it yet."}</div></div>
    <div class="row-btns">
      ${d.has_project ? `<button class="btn small danger-fill" data-drawing="0">Delete the project</button>` : ""}
      <button class="btn small ${d.has_project ? "" : "danger-fill"}" data-drawing="1">${d.has_project ? "Project and drawing file" : "Delete the drawing file"}</button>
      <button class="btn small" data-cancel>Cancel</button></div>`;
  row.after(box);
  box.querySelector("[data-cancel]").onclick = () => box.remove();
  box.querySelectorAll("[data-drawing]").forEach((b) => b.onclick = async () => {
    try {
      const out = await api("POST", "/api/project/delete", { path: d.path, drawing: b.dataset.drawing === "1" });
      if (out.closed) {
        S.snap = null; S.drawings = {}; S.sheet = null; S.sel = null; S.level = 0;
        $("#fileName").textContent = "";
        updateSteps();
      }
      toast(b.dataset.drawing === "1" ? `Deleted ${d.name} and its project.` : `Deleted the project for ${d.name}. The drawing is still there to start again.`);
      await refreshStatus();
      renderHome();
    } catch (e) { toast(e.message, true); }
  });
}

async function openDrawing(path) {
  try {
    const summary = await runJob(api("POST", "/api/open", { path }));
    await afterOpen(summary);
  } catch (e) { toast(e.message, true); }
}

async function uploadFile(file) {
  const hosted = !!(S.status && S.status.hosted);
  if (!(hosted ? /\.dxf$/i : /\.(dwg|dxf)$/i).test(file.name)) { toast(hosted ? "Online, Studio opens DXF files: save the drawing as DXF first." : "Choose a .dwg or .dxf file.", true); return; }
  try {
    showBusy("Uploading " + file.name, `${(file.size / 1e6).toFixed(1)} MB`);
    const summary = await runJob(api("POST", `/api/upload?name=${encodeURIComponent(file.name)}`, undefined, file));
    await afterOpen(summary);
  } catch (e) { hideBusy(); toast(e.message, true); }
}

async function afterOpen() {
  S.drawings = {}; S.sheet = null; S.level = 0; S.sel = null; S.fitted = {}; S.dismissEmpty = false;
  setSnap(await api("GET", "/api/project"));
  await refreshStatus();
  setStep(S.snap.has_ga ? "ga" : "plans");
  if (window.agentRefresh) window.agentRefresh();          // the agent panel shows this project's run, if any
  if (!S.snap.design_code) await askDesignCode();          // a new project: the code first
  if (S.snap.ga_detected) askExistingGA();
}

/* The design code: asked when a project starts, and from the Design step to change it. Resolves once chosen. */
function askDesignCode(changing) {
  return new Promise((resolve) => {
    const box = $("#codeChoice");
    const WHAT = { frame: "beams and columns", slabs: "slabs", foundations: "foundations", stairs: "stairs", details: "drawings", calcs: "calculations" };
    const cur = S.snap.design_code;
    $("#codeOptions").innerHTML = (S.snap.codes || []).map((c) => {
      const parts = Object.keys(WHAT);
      const done = parts.filter((p) => c.ready[p]), todo = parts.filter((p) => !c.ready[p]);
      const ready = !todo.length ? "<b>Everything ready</b>"
        : done.length ? `<b>Ready: ${done.map((p) => WHAT[p]).join(", ")}</b><br><i>Coming next: ${todo.map((p) => WHAT[p]).join(", ")}</i>`
        : `<i>Coming after Eurocode 2 is complete</i>`;
      return `<button class="choice-opt ${c.key === cur ? "current" : c.key === "bs8110" && !cur ? "primary" : ""}" data-code="${c.key}" ${c.ready.frame ? "" : "disabled"}>
        <b>${esc(c.name)}</b><span>${esc(c.about)} Ultimate loads ${esc(c.uls)}.</span><span class="ready">${ready}</span></button>`;
    }).join("");
    $("#codeFoot").textContent = changing ? "Changing the code means the design, the drawings and the calculations are made again to the new code." : "";
    box.hidden = false;
    $$("#codeOptions [data-code]").forEach((b) => b.onclick = async () => {
      try { setSnap(await api("POST", "/api/design/code", { code: b.dataset.code })); }
      catch (e) { toast(e.message, true); return; }
      box.hidden = true;
      toast(`Design code: ${b.querySelector("b").textContent}.`);
      resolve(S.snap.design_code);
    });
  });
}
window.askDesignCode = askDesignCode;

/* The drawing looks like a GA already: use it, or create a new one from it as architecture? */
function askExistingGA() {
  const det = S.snap.ga_detected;
  $("#gaChoiceFile").textContent = S.snap.file;
  $("#gaChoiceWhy").innerHTML = det.reasons.map((r) => `<li>${esc(r.charAt(0).toUpperCase() + r.slice(1))}.</li>`).join("");
  $("#gaChoice").hidden = false;
  const answer = async (use) => {
    $("#gaUse").disabled = $("#gaNew").disabled = true;
    try {
      const out = await api("POST", "/api/existing-ga", { use });
      $("#gaChoice").hidden = true;
      S.drawings = {}; S.fitted = {}; S.level = 0; S.sel = null; S.sheet = null;
      setSnap(out);
      setStep(use ? "ga" : "plans");
      if (use) importedToast(out.report);
    } catch (e) { toast(e.message, true); }
    finally { $("#gaUse").disabled = $("#gaNew").disabled = false; }
  };
  $("#gaUse").onclick = () => answer(true);
  $("#gaNew").onclick = () => answer(false);
  $("#gaUse").focus();
}

function importedToast(r) {
  const sum = (k) => r.levels.reduce((a, l) => a + (l[k] || 0), 0);
  const extra = [sum("void_bays") && `${sum("void_bays")} void bays`, sum("stair_bays") && `${sum("stair_bays")} stair bays`].filter(Boolean);
  toast(`Read ${r.levels.length} framing level${r.levels.length === 1 ? "" : "s"} from the GA: ${sum("columns")} columns, ${sum("beam_segments")} beam segments, `
    + `${sum("slab_bays")} slab bays${extra.length ? ", " + extra.join(", ") : ""}. Check them, then go to Design.`);
}

/* The engineer says this drawing is a GA (whether or not Studio spotted it): read its columns, beams, slabs,
   voids and stairs. */
async function importGA() {
  if (S.snap && S.snap.has_ga && !confirm("Read the GA from the drawing? The current layout is replaced (Undo brings it back).")) return;
  try {
    const out = await api("POST", "/api/existing-ga", { use: true });
    S.drawings = {}; S.fitted = {}; S.level = 0; S.sel = null; S.sheet = null;
    setSnap(out);
    setStep("ga");
    importedToast(out.report);
  } catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------------ plans */

async function renderPlans() {
  if (!S.snap) return;
  if (!S.sheet) {
    $("#sheetView").innerHTML = `<div style="display:grid;place-items:center;height:100%" class="muted">Drawing the sheet…</div>`;
    S.sheet = await api("GET", "/api/sheet");
  }
  const sh = S.sheet, views = S.snap.views;
  const byId = Object.fromEntries(views.map((v) => [v.id, v]));
  const flip = (y) => sh.h - y;
  let d = "";
  for (const f of sh.lines) {
    d += `M${f[0]} ${flip(f[1])}`;
    for (let k = 2; k < f.length; k += 2) d += `L${f[k]} ${flip(f[k + 1])}`;
  }
  const pad = sh.w * 0.02;
  let svg = `<svg viewBox="${-pad} ${-pad} ${sh.w + 2 * pad} ${sh.h + 2 * pad}" preserveAspectRatio="xMidYMid meet">
    <path d="${d}" stroke="#9aa1ad" stroke-width="0.7" vector-effect="non-scaling-stroke"/>`;
  for (const v of sh.views) {
    const cur = byId[v.id] || v;
    const [x0, y0, x1, y1] = v.rect;
    const framed = S.snap.levels.some((l) => l.plan_id === v.id);        // a roof GA frames a level too
    const cls = framed ? "framed" : cur.kind === "roof" ? "roof" : "";
    svg += `<rect class="v-rect ${cls}" data-id="${v.id}" x="${x0}" y="${flip(y1)}" width="${x1 - x0}" height="${y1 - y0}" rx="4"><title>${esc(cur.title)}</title></rect>
      <text class="v-label ${cls}" x="${x0}" y="${flip(y1) - 6}" font-size="${Math.max(sh.w / 90, 8)}">${esc(cur.title)}${cls === "framed" ? " ✓" : ""}</text>`;
  }
  $("#sheetView").innerHTML = svg + "</svg>";
  $$(".v-rect").forEach((r) => r.onclick = () => {
    const v = byId[r.dataset.id];
    if (v.kind === "elevation" || v.kind === "section") { toast(`${v.title} is ${v.kind === "section" ? "a section" : "an elevation"}, not a plan.`); return; }
    setPlan(v.id, !v.include);
  });

  const plans = views.filter((v) => v.kind === "floor" || v.kind === "roof" || (v.kind === "other_plan" && v.include))
    .sort((a, b) => a.order - b.order);
  const levelsByPlan = Object.fromEntries(S.snap.levels.map((l) => [l.plan_id, l]));
  $("#planList").innerHTML = plans.map((v, k) => {
    const lv = levelsByPlan[v.id];
    const sub = lv ? `Framing: <b>${esc(lv.name)}</b> (${v.size_m[0]} × ${v.size_m[1]} m)` :
      v.kind === "roof" ? "Roof plan: shown to Claude for the roof shape" : `${v.size_m[0]} × ${v.size_m[1]} m, not framed`;
    return `<div class="plan-row ${lv ? "on" : ""}">
      <input type="checkbox" data-id="${v.id}" ${v.include ? "checked" : ""} ${v.kind === "roof" ? 'title="Include the roof plan as a storey"' : ""}>
      <div style="min-width:0">${planName(v)}<div class="s">${sub}</div></div>
      <div class="order">
        <button data-move="-1" data-k="${k}" title="Lower" ${k === 0 ? "disabled" : ""}><svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>
        <button data-move="1" data-k="${k}" title="Higher" ${k === plans.length - 1 ? "disabled" : ""}><svg viewBox="0 0 24 24"><path d="m6 15 6-6 6 6"/></svg></button>
      </div></div>`;
  }).reverse().join("") || `<p class="muted">No floor plan was recognised. Pick one from “Other views” below.</p>`;
  $$("#planList input[type=checkbox]").forEach((c) => c.onchange = () => setPlan(c.dataset.id, c.checked));
  $$("#planList [data-move]").forEach((b) => b.onclick = () => movePlan(plans, +b.dataset.k, +b.dataset.move));

  const others = views.filter((v) => !plans.includes(v));
  $("#otherList").innerHTML = others.map((v) => `<div class="plan-row ${v.include ? "on" : ""}">
      <input type="checkbox" data-id="${v.id}" ${v.include ? "checked" : ""} ${v.kind === "elevation" || v.kind === "section" ? "disabled" : ""}>
      <div style="min-width:0">${planName(v)}<div class="s">${esc(v.kind.replace("_", " "))}${v.note ? " · " + esc(v.note) : ""}</div></div></div>`).join("");
  $$("#otherList input[type=checkbox]").forEach((c) => c.onchange = () => setPlan(c.dataset.id, c.checked));
  $$("#planList .ren, #otherList .ren, #planList .t.renamable, #otherList .t.renamable").forEach((el) => {
    const go = (e) => { e.stopPropagation(); startRename(el.closest("[data-plan]")); };
    if (el.classList.contains("ren")) el.onclick = go; else el.ondblclick = go;
  });

  const g = S.snap.grid;
  const card = $("#gridCard");
  if (!g) { card.innerHTML = `<div class="row"><span class="badge warn">!</span><div>Tick at least one floor plan.</div></div>`; }
  else {
    const ok = g.source === "drawn" && !g.notes.length;
    const labels = (arr) => arr.length ? `${esc(arr[0].label)}–${esc(arr[arr.length - 1].label)}` : "";
    card.innerHTML = `<div class="row"><span class="badge ${ok ? "ok" : "warn"}">${ok ? '<svg viewBox="0 0 24 24"><path d="m5 12 5 5 9-10"/></svg>' : "!"}</span>
      <div><b>${g.source === "drawn" ? "Structural grid read from the drawing" : "Grid derived from the walls"}</b>
      <div class="small muted">${g.v.length} × ${g.h.length} lines (${labels(g.v)} and ${labels([...g.h].reverse())}). Everything Claude places snaps to it.</div>
      ${g.notes.map((n) => `<div class="small" style="color:var(--warn);margin-top:4px">${esc(n)}</div>`).join("")}</div></div>`;
  }
  $("#toGaBtn").disabled = !S.snap.levels.length;
}

/* A plan's name on the Plans step, with a pencil to rename it (double-clicking the name works too). */
function planName(v) {
  return `<div data-plan="${v.id}"><div class="t"><span class="t renamable" title="Double-click to rename">${esc(v.title)}</span>
      <button class="ren" title="Rename this plan" aria-label="Rename ${esc(v.title)}"><svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13.5 6.5 4 4"/></svg></button></div>
    ${v.drawn_title ? `<div class="drawn">On the drawing: ${esc(v.drawn_title)}</div>` : ""}</div>`;
}

function startRename(box) {
  if (!box || box.querySelector(".rename-in")) return;
  const id = box.dataset.plan, v = S.snap.views.find((x) => x.id === id);
  const head = box.querySelector("div.t");
  head.innerHTML = `<input class="rename-in" maxlength="80" value="${esc(v.title)}" placeholder="${esc(v.drawn_title || v.title)}">`;
  const inp = head.querySelector("input");
  inp.focus(); inp.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const title = inp.value.trim() || v.drawn_title || v.title;
    if (!save || title === v.title) { renderPlans(); return; }
    try {
      setSnap(await api("PUT", "/api/plans", [{ id, title }]));
      S.drawings = {}; S.fitted = {};
      toast(`Renamed to ${title}.`);
    } catch (e) { toast(e.message, true); }
    renderPlans();
  };
  inp.onkeydown = (e) => { if (e.key === "Enter") finish(true); if (e.key === "Escape") finish(false); };
  inp.onblur = () => finish(true);
  inp.onclick = (e) => e.stopPropagation();
}

async function setPlan(id, include) {
  try { setSnap(await api("PUT", "/api/plans", [{ id, include }])); S.drawings = {}; S.fitted = {}; renderPlans(); }
  catch (e) { toast(e.message, true); }
}

async function movePlan(plans, k, dir) {
  const a = plans[k], b = plans[k + dir];
  if (!a || !b) return;
  try { setSnap(await api("PUT", "/api/plans", [{ id: a.id, order: b.order }, { id: b.id, order: a.order }])); renderPlans(); }
  catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------------ GA: data helpers */

const lvl = () => S.snap && S.snap.levels[S.level];
const res = () => S.snap && S.snap.ga && S.snap.ga[S.level];
const grid = () => S.snap && S.snap.grid;

function findSel(sel) {
  const r = S.snap && S.snap.ga && S.snap.ga[sel.level];
  if (!r) return null;
  if (sel.kind === "col") return r.columns.find((c) => c.key === sel.key || c.id === sel.id);
  if (sel.kind === "beam") return r.beams.find((b) => b.key === sel.key) || r.beams.find((b) => b.id === sel.id);
  if (sel.kind === "slab") return r.slabs.find((s) => s.id === sel.id);
  if (sel.kind === "opening") return (r.openings || []).find((o) => o.bay === sel.id);
  return null;
}

function ref(i, j) {
  const g = grid();
  return g.alpha_first === "H" ? `${g.h[j].label}/${g.v[i].label}` : `${g.v[i].label}/${g.h[j].label}`;
}
function bayName(i, j) {
  const g = grid();
  return `${g.h[j + 1].label}-${g.h[j].label}/${g.v[i].label}-${g.v[i + 1].label}`;
}

/* ------------------------------------------------------------------ GA: render */

async function renderGA(fit) {
  if (!S.snap || !S.snap.levels.length) return;
  renderRail();
  const l = lvl();
  if (!S.drawings[l.plan_id]) {
    try { S.drawings[l.plan_id] = await api("GET", `/api/plan/${l.plan_id}/drawing`); }
    catch (e) { toast(e.message, true); return; }
    buildArch();
  } else if ($("#lArch").dataset.plan !== l.plan_id) buildArch();
  if (fit || !S.fitted[l.plan_id]) { fitView(); S.fitted[l.plan_id] = true; }
  drawGrid();
  drawGA();
  renderSide();
  updateEmpty();
  applyView();
}

function renderRail() {
  const ga = S.snap.ga || [];
  $("#levelList").innerHTML = S.snap.levels.map((l, k) => {
    const r = ga[k] || { counts: {} }, c = r.counts || {};
    const badge = c.errors ? `<span class="count err">${c.errors} to fix</span>` : c.warnings ? `<span class="count warn">${c.warnings} to check</span>` :
      c.columns ? `<span class="count ok">no issues</span>` : "";
    return `<button class="level ${k === S.level ? "active" : ""}" data-k="${k}">
      <div class="t">${esc(l.name)} framing</div>
      <div class="s">${S.snap.mode === "ga" ? `Read from the ${esc(l.over.toLowerCase())}` : `Columns through the ${esc(l.over.toLowerCase())}`}</div>
      <div class="n"><span><b>${c.columns || 0}</b> col</span><span><b>${c.beams || 0}</b> beams</span><span><b>${c.slabs || 0}</b> slabs</span>${badge}</div>
    </button>`;
  }).join("");
  $$("#levelList .level").forEach((b) => b.onclick = () => { S.level = +b.dataset.k; S.sel = null; renderGA(false); });

  const names = { arch: ["Architecture", "var(--ink-2)"], rooms: ["Room names", "#a3a9b3"], grid: ["Grid", "var(--grid)"], dims: ["Grid dimensions", "#5b6472"], flow: ["Roof water flow", "#7c3aed"], slabs: ["Slabs", "var(--slab)"], loads: ["Imposed loads by use", "#e0a100"],
    beams: ["Beams", "var(--beam)"], cols: ["Columns", "var(--col)"], ghost: ["Columns below", "#8b93a1"], labels: ["Labels", "#6b7280"], issues: ["Check markers", "#e08a00"] };
  $("#layerToggles").innerHTML = Object.entries(names).map(([k, [n, c]]) =>
    `<label><input type="checkbox" data-layer="${k}" ${S.layers[k] ? "checked" : ""}><span class="sw" style="background:${c}"></span>${n}</label>`).join("");
  $$("#layerToggles input").forEach((c) => c.onchange = () => { S.layers[c.dataset.layer] = c.checked; showArch(); drawGA(); drawGrid(); applyView(); });
  renderRoofPanel();
}

/* ------------------------------------------------------------------ the roof */

const FLOW_NAMES = { "left-right": "Left–right", "up-down": "Up–down", both: "Both ways (hipped)" };
const isRoofLevel = () => S.snap && S.snap.roof_level && lvl() && lvl().plan_id === S.snap.roof_level;

function renderRoofPanel() {
  const el = $("#roofPanel");
  if (!isRoofLevel()) { el.innerHTML = ""; return; }
  if (!S.roofZones || S.roofZonesFor !== S.snap.file) {
    S.roofZones = ((S.snap.roof || {}).zones || []).map((z) => ({ ...z }));
    S.roofZonesFor = S.snap.file;
  }
  const zones = S.roofZones;
  el.innerHTML = `<div class="roof-panel"><h3>Roof: water flow</h3>
    <p>The roof sits on the walls perpendicular to the water flow. Studio puts beams round the perimeter, and a beam (with columns) wherever those walls are more than 6 m apart.</p>
    ${zones.length ? zones.map((z, k) => `<div class="zone"><span>${esc(z.from)}–${esc(z.to)}</span>
      <select data-k="${k}">${Object.entries(FLOW_NAMES).map(([v, n]) => `<option value="${v}" ${z.flow === v ? "selected" : ""}>${n}</option>`).join("")}</select>
      <button class="x" data-del="${k}" title="Remove this zone">×</button>${z.why ? `<span class="why">${esc(z.why)}</span>` : ""}</div>`).join("")
      : `<p class="muted">No flow read yet.</p>`}
    <div class="zone-add"><input id="zFrom" placeholder="A/1"><input id="zTo" placeholder="Q/2">
      <select id="zFlow">${Object.entries(FLOW_NAMES).map(([v, n]) => `<option value="${v}">${n}</option>`).join("")}</select>
      <button class="btn small" id="zAdd">Add zone</button></div>
    <div class="roof-btns"><button class="btn primary small" id="roofFrame" ${zones.length ? "" : "disabled"}>Frame the roof by the rules</button>
      <button class="btn small" id="roofRead" ${S.status && S.status.ai ? "" : "disabled"}>Ask Claude to read the roof plan</button></div></div>`;
  $$("#roofPanel select[data-k]").forEach((s) => s.onchange = () => { zones[+s.dataset.k].flow = s.value; drawScreen(); });
  $$("#roofPanel [data-del]").forEach((b) => b.onclick = () => { zones.splice(+b.dataset.del, 1); renderRoofPanel(); drawScreen(); });
  $("#zAdd").onclick = () => {
    const from = $("#zFrom").value.trim(), to = $("#zTo").value.trim();
    if (!nodeOf(from) || !nodeOf(to)) { toast("Give two grid intersections, like A/1 and Q/2.", true); return; }
    zones.push({ from, to, flow: $("#zFlow").value, why: "Set by the engineer." });
    renderRoofPanel(); drawScreen();
  };
  $("#roofFrame").onclick = async () => {
    try {
      const out = await api("POST", "/api/roof/frame", { zones });
      S.roofZones = null; setSnap(out); S.drawings = {}; renderGA(false); setTab("assistant");
      toast("Roof framed by the rules. See the summary in the Assistant.");
    } catch (e) { toast(e.message, true); }
  };
  $("#roofRead").onclick = async () => {
    try {
      showBusy("Claude is reading the roof plan…", "");
      const out = await runJob(api("POST", "/api/roof/read"), { overlay: true });
      S.roofZones = null; setSnap(out); S.drawings = {}; renderGA(false); setTab("assistant");
    } catch (e) { toast(e.message, true); }
  };
}

/* the flow zones on the roof level: a dashed outline and arrows showing which way the water runs */
function drawFlow() {
  if (!isRoofLevel() || !S.layers.flow) return "";
  const zones = S.roofZones || ((S.snap.roof || {}).zones || []);
  let h = "";
  for (const z of zones) {
    const a = nodeOf(z.from), b = nodeOf(z.to);
    if (!a || !b) continue;
    const [x0, y0] = toScreen(Math.min(a[0], b[0]), Math.max(a[1], b[1])), [x1, y1] = toScreen(Math.max(a[0], b[0]), Math.min(a[1], b[1]));
    h += `<rect class="flow-zone" x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}"/>`;
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, L = Math.max(14, Math.min(40, Math.min(x1 - x0, y1 - y0) / 3));
    const lr = `<path class="flow-arrow" d="M${cx - L} ${cy}H${cx + L}M${cx - L + 7} ${cy - 5}L${cx - L} ${cy}L${cx - L + 7} ${cy + 5}M${cx + L - 7} ${cy - 5}L${cx + L} ${cy}L${cx + L - 7} ${cy + 5}"/>`;
    const ud = `<path class="flow-arrow" d="M${cx} ${cy - L}V${cy + L}M${cx - 5} ${cy - L + 7}L${cx} ${cy - L}L${cx + 5} ${cy - L + 7}M${cx - 5} ${cy + L - 7}L${cx} ${cy + L}L${cx + 5} ${cy + L - 7}"/>`;
    h += z.flow === "left-right" ? lr : z.flow === "up-down" ? ud : lr + ud;
    h += `<text class="flow-label" x="${cx}" y="${cy + L + 14}" text-anchor="middle">water ${z.flow === "both" ? "both ways" : z.flow}</text>`;
  }
  return h;
}

function buildArch() {
  const l = lvl(), data = S.drawings[l.plan_id], g = $("#lArch");
  g.dataset.plan = l.plan_id;
  const order = ["furniture", "other", "text", "dimension", "window", "door", "stair", "column", "wall"];
  let html = "";
  for (const grp of order) {
    const polys = data.groups[grp] || [];
    if (!polys.length) continue;
    let d = "";
    for (const f of polys) {
      d += `M${f[0]} ${f[1]}`;
      for (let k = 2; k < f.length; k += 2) d += `L${f[k]} ${f[k + 1]}`;
    }
    html += `<path class="a-${grp}" d="${d}"/>`;
  }
  g.innerHTML = html;
  S.snapPts = null;
  showArch();
}

function showArch() { $("#lArch").style.display = S.layers.arch ? "" : "none"; }

function extents() {
  const g = grid(), d = S.drawings[lvl().plan_id];
  let [x0, y0, x1, y1] = d.box;
  if (g) {
    x0 = Math.min(x0, g.v[0].pos); x1 = Math.max(x1, g.v[g.v.length - 1].pos);
    y0 = Math.min(y0, g.h[0].pos); y1 = Math.max(y1, g.h[g.h.length - 1].pos);
  }
  return [x0, y0, x1, y1];
}

function gridFrame() {
  const g = grid();
  const xs = g.v.map((a) => a.pos), ys = g.h.map((a) => a.pos);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const m = Math.max(x1 - x0, y1 - y0) * 0.07 + 1500;
  return { x0, x1, y0, y1, m };
}

function fitView() {
  S.moved = false;
  const svg = $("#canvas"), W = svg.clientWidth || 800, H = svg.clientHeight || 600;
  let [x0, y0, x1, y1] = extents();
  if (grid()) { const f = gridFrame(); x0 = Math.min(x0, f.x0 - f.m); x1 = Math.max(x1, f.x1 + f.m); y0 = Math.min(y0, f.y0 - f.m); y1 = Math.max(y1, f.y1 + f.m); }
  const padT = 96, padB = 60, padX = 40;
  const s = Math.min((W - 2 * padX) / (x1 - x0), (H - padT - padB) / (y1 - y0));
  S.view.s = s;
  S.view.tx = padX + ((W - 2 * padX) - (x1 - x0) * s) / 2 - x0 * s;
  S.view.ty = padT + ((H - padT - padB) - (y1 - y0) * s) / 2 + y1 * s;
}

const toScreen = (x, y) => [S.view.s * x + S.view.tx, -S.view.s * y + S.view.ty];
const toWorld = (px, py) => [(px - S.view.tx) / S.view.s, (S.view.ty - py) / S.view.s];

let viewQueued = false;
function applyView() {
  if (viewQueued) return;
  viewQueued = true;
  requestAnimationFrame(() => {
    viewQueued = false;
    const { s, tx, ty } = S.view;
    $("#world").setAttribute("transform", `matrix(${s} 0 0 ${-s} ${tx} ${ty})`);
    sizeColumns();
    drawScreen();
    drawMeasure();
    drawScale();
  });
}

function drawGrid() {
  const g = grid(), el = $("#lGrid");
  if (!g || !S.layers.grid) { el.innerHTML = ""; return; }
  const f = gridFrame();
  let d = "";
  for (const a of g.v) d += `M${a.pos} ${f.y0 - f.m * 0.72}L${a.pos} ${f.y1 + f.m * 0.72}`;
  for (const a of g.h) d += `M${f.x0 - f.m * 0.72} ${a.pos}L${f.x1 + f.m * 0.72} ${a.pos}`;
  el.innerHTML = `<path class="g-line" d="${d}"/>`;
}

function issueFor(kind, id) {
  const r = res();
  if (!r) return null;
  const hits = r.issues.filter((i) => i.element === id);
  if (hits.some((i) => i.severity === "error")) return "err";
  if (hits.some((i) => i.severity === "warning")) return "warn";
  return null;
}

function drawGA() {
  const r = res(), g = grid();
  const L = S.layers;
  if (!r || !g) { ["#lSlabs", "#lBeams", "#lCols", "#lGhost", "#lSel"].forEach((s) => $(s).innerHTML = ""); return; }
  // slabs: bays filled, panel outlines drawn where a panel ends
  let sh = "";
  if (L.slabs) {
    for (const s of r.slabs) {
      const own = new Set(s.bays.map(([i, j]) => `${i},${j}`));
      let edges = "";
      for (const [i, j] of s.bays) {
        const x0 = g.v[i].pos, x1 = g.v[i + 1].pos, y0 = g.h[j].pos, y1 = g.h[j + 1].pos;
        sh += `<rect class="slab-bay${L.loads ? ` use-${s.use || "default"}` : ""}" data-kind="slab" data-id="${s.id}" x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}"/>`;
        if (!own.has(`${i},${j - 1}`)) edges += `M${x0} ${y0}L${x1} ${y0}`;
        if (!own.has(`${i},${j + 1}`)) edges += `M${x0} ${y1}L${x1} ${y1}`;
        if (!own.has(`${i - 1},${j}`)) edges += `M${x0} ${y0}L${x0} ${y1}`;
        if (!own.has(`${i + 1},${j}`)) edges += `M${x1} ${y0}L${x1} ${y1}`;
      }
      sh += `<path class="slab-edge" d="${edges}"/>`;
    }
    // voids and stairwells: the bay outlined and crossed, the office's sign for no slab
    for (const o of r.openings || []) {
      const [x0, y0, x1, y1] = o.rect;
      sh += `<rect class="opening ${o.kind}" data-kind="opening" data-id="${esc(o.bay)}" x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}"/>`
        + `<path class="opening-x ${o.kind}" d="M${x0} ${y0}L${x1} ${y1}M${x0} ${y1}L${x1} ${y0}"/>`;
    }
  }
  $("#lSlabs").innerHTML = sh;
  let bh = "";
  if (L.beams) {
    for (const b of r.beams) {
      const [ax, ay] = b.a, [bx, by] = b.b, w = b.section[0], half = w / 2;
      const cls = issueFor("beam", b.id) || "";
      const x = Math.min(ax, bx) - (ay === by ? 0 : half), y = Math.min(ay, by) - (ay === by ? half : 0);
      const W = ay === by ? Math.abs(bx - ax) : w, H = ay === by ? w : Math.abs(by - ay);
      bh += `<rect class="beam ${cls}" data-kind="beam" data-id="${b.id}" data-key="${esc(b.key)}" x="${x}" y="${y}" width="${W}" height="${H}"/>`;
    }
  }
  $("#lBeams").innerHTML = bh;
  let gh = "";
  if (L.ghost && S.level > 0) {
    const here = new Set(r.columns.map((c) => c.ref));
    for (const rf of r.ghost_columns || []) {
      if (here.has(rf)) continue;
      const p = nodeOf(rf);
      if (p) gh += `<rect class="ghost" x="${p[0] - 200}" y="${p[1] - 200}" width="400" height="400"/>`;
    }
  }
  $("#lGhost").innerHTML = gh;
  let ch = "";
  if (L.cols) {
    for (const c of r.columns) {
      const cls = issueFor("col", c.id) || "";
      ch += `<rect class="col ${cls}" data-kind="col" data-id="${c.id}" data-key="${esc(c.key)}" data-x="${c.x + (c.offset ? c.offset[0] : 0)}" data-y="${c.y + (c.offset ? c.offset[1] : 0)}" data-w="${c.section[0]}" data-h="${c.section[1]}"/>`;
    }
  }
  $("#lCols").innerHTML = ch;
  sizeColumns();
  drawSelection();
}

function nodeOf(rf) {
  const g = grid();
  for (let i = 0; i < g.v.length; i++) for (let j = 0; j < g.h.length; j++) if (ref(i, j) === rf) return [g.v[i].pos, g.h[j].pos];
  return null;
}

function sizeColumns() {
  const min = 7 / S.view.s;
  for (const el of $("#lCols").children) {
    const w = Math.max(+el.dataset.w, min), h = Math.max(+el.dataset.h, min);
    el.setAttribute("x", +el.dataset.x - w / 2); el.setAttribute("y", +el.dataset.y - h / 2);
    el.setAttribute("width", w); el.setAttribute("height", h);
  }
}

function drawSelection() {
  const el = $("#lSel");
  el.innerHTML = "";
  if (!S.sel || S.sel.level !== S.level) return;
  const o = findSel(S.sel), g = grid();
  if (!o) return;
  const pad = 10 / S.view.s;
  if (S.sel.kind === "col") el.innerHTML = `<rect class="sel" x="${o.x - 350}" y="${o.y - 350}" width="700" height="700"/>`;
  if (S.sel.kind === "beam") {
    const x0 = Math.min(o.a[0], o.b[0]) - 250, y0 = Math.min(o.a[1], o.b[1]) - 250;
    el.innerHTML = `<rect class="sel" x="${x0}" y="${y0}" width="${Math.abs(o.b[0] - o.a[0]) + 500}" height="${Math.abs(o.b[1] - o.a[1]) + 500}"/>`;
  }
  if (S.sel.kind === "slab") el.innerHTML = o.bays.map(([i, j]) =>
    `<rect class="sel" style="stroke-width:1.5" x="${g.v[i].pos}" y="${g.h[j].pos}" width="${g.v[i + 1].pos - g.v[i].pos}" height="${g.h[j + 1].pos - g.h[j].pos}"/>`).join("");
  if (S.sel.kind === "opening") el.innerHTML = `<rect class="sel" style="stroke-width:1.5" x="${o.rect[0]}" y="${o.rect[1]}" width="${o.rect[2] - o.rect[0]}" height="${o.rect[3] - o.rect[1]}"/>`;
  void pad;
}

/* labels, bubbles and pins live in screen space so they stay readable at any zoom */
function drawScreen() {
  const layer = $("#screenLayer"), g = grid(), r = res();
  if (!g || !S.snap) { layer.innerHTML = ""; return; }
  const { s } = S.view;
  const W = $("#canvas").clientWidth, H = $("#canvas").clientHeight;
  const inView = (x, y, m = 40) => x > -m && y > -m && x < W + m && y < H + m;
  let h = "";
  if (S.layers.rooms && S.layers.arch) {
    const d = S.drawings[lvl().plan_id];
    if (d && s * 1000 > 9) {
      for (const t of d.texts) {
        if (t.g !== "text" || t.t.length < 4 || !/[A-Za-z]{3}/.test(t.t)) continue;
        const [x, y] = toScreen(t.x, t.y);
        if (inView(x, y)) h += `<text class="lbl room" x="${x}" y="${y}">${esc(t.t)}</text>`;
      }
    }
  }
  if (r && S.layers.labels) {
    if (S.layers.slabs) for (const sl of r.slabs) {
      const [x, y] = toScreen(sl.at[0], sl.at[1]);
      const big = Math.min(sl.lx, sl.ly) * s;
      const load = S.layers.loads ? ` · ${sl.qk != null ? sl.qk : sl.use === "roof" ? "roof" : "basis"} kN/m²` : "";
      if (big > 44 && inView(x, y)) h += `<text class="lbl s" x="${x}" y="${y - 2}" text-anchor="middle">${sl.id}</text><text class="lbl s2" x="${x}" y="${y + 11}" text-anchor="middle">${S.layers.loads ? esc((sl.use_label || "").split(/[ ,]/)[0]) + load : `${sl.thickness} ${sl.type === "two-way" ? "2-way" : "1-way"}`}</text>`;
    }
    if (S.layers.slabs) for (const o of r.openings || []) {
      const [x, y] = toScreen((o.rect[0] + o.rect[2]) / 2, (o.rect[1] + o.rect[3]) / 2);
      if (Math.min(o.rect[2] - o.rect[0], o.rect[3] - o.rect[1]) * s > 40 && inView(x, y))
        h += `<text class="lbl opening-t ${o.kind}" x="${x}" y="${y + 4}" text-anchor="middle">${o.kind === "stair" ? "STAIR" : "VOID"}</text>`;
    }
    if (S.layers.beams) for (const b of r.beams) {
      const len = b.span * s;
      if (len < 58) continue;
      const [x, y] = toScreen((b.a[0] + b.b[0]) / 2, (b.a[1] + b.b[1]) / 2);
      if (!inView(x, y)) continue;
      const vert = b.a[0] === b.b[0];
      const txt = len > 120 ? `${b.id} ${b.section[0]}×${b.section[1]}` : b.id;
      h += vert ? `<text class="lbl b" transform="translate(${x - 6} ${y}) rotate(-90)" text-anchor="middle">${txt}</text>`
        : `<text class="lbl b" x="${x}" y="${y - 6}" text-anchor="middle">${txt}</text>`;
    }
    if (S.layers.cols && s * 1000 > 14) for (const c of r.columns) {
      const [x, y] = toScreen(c.x, c.y);
      if (inView(x, y)) h += `<text class="lbl c" x="${x + 6}" y="${y - 6}">${c.id}</text>`;
    }
  }
  if (S.layers.grid) {
    const f = gridFrame(), R = 12;
    const top = toScreen(0, f.y1 + f.m * 0.72)[1] - R, bot = toScreen(0, f.y0 - f.m * 0.72)[1] + R;
    const lef = toScreen(f.x0 - f.m * 0.72, 0)[0] - R, rig = toScreen(f.x1 + f.m * 0.72, 0)[0] + R;
    const yT = Math.max(top, R + 66), yB = Math.min(bot, H - R - 52), xL = Math.max(lef, R + 4), xR = Math.min(rig, W - R - 4);
    for (const a of g.v) {
      const x = toScreen(a.pos, 0)[0];
      if (x < -R || x > W + R) continue;
      for (const y of [yT, yB]) h += `<g class="bubble"><circle cx="${x}" cy="${y}" r="${R}"/><text x="${x}" y="${y}" font-size="${a.label.length > 2 ? 9 : 12}">${esc(a.label)}</text></g>`;
    }
    for (const a of g.h) {
      const y = toScreen(0, a.pos)[1];
      if (y < -R || y > H + R) continue;
      for (const x of [xL, xR]) h += `<g class="bubble"><circle cx="${x}" cy="${y}" r="${R}"/><text x="${x}" y="${y}" font-size="${a.label.length > 2 ? 9 : 12}">${esc(a.label)}</text></g>`;
    }
    if (S.layers.dims) h += gridDims(g, yT + R + 20, yT + R + 40, xL + R + 20, xL + R + 40);
  }
  h += drawFlow();
  if (r && S.layers.issues) {
    r.issues.forEach((it, k) => {
      if (!it.at || it.severity === "info") return;
      const [x, y] = toScreen(it.at[0], it.at[1]);
      if (!inView(x, y)) return;
      h += it.severity === "error"
        ? `<g class="issue-pin error" data-issue="${k}" style="cursor:pointer"><circle cx="${x + 9}" cy="${y - 9}" r="8"/><text x="${x + 9}" y="${y - 9}">!</text><title>${esc(it.message)}</title></g>`
        : `<g class="issue-pin warning dot" data-issue="${k}" style="cursor:pointer"><circle cx="${x + 7}" cy="${y - 7}" r="4.5"/><title>${esc(it.message)}</title></g>`;
    });
  }
  layer.innerHTML = h;
  $$(".issue-pin", layer).forEach((p) => p.onclick = (e) => { e.stopPropagation(); focusIssue(+p.dataset.issue); });
}

/* Dimension strings between grid lines: the overall dimension nearest the bubbles, bay by bay inside it. */
function gridDims(g, yOverall, yBays, xOverall, xBays) {
  const tick = (x, y) => `M${x - 4} ${y + 4}L${x + 4} ${y - 4}`;
  let d = "", t = "";
  const row = (axes, fixed, vertical) => {
    const pts = axes.map((a) => (vertical ? toScreen(0, a.pos)[1] : toScreen(a.pos, 0)[0]));
    const line = (p0, p1, at) => vertical ? `M${at} ${p0}L${at} ${p1}` : `M${p0} ${at}L${p1} ${at}`;
    const mark = (q, at) => vertical ? tick(at, q) : tick(q, at);
    const label = (p0, p1, at, mm) => {
      const mid = (p0 + p1) / 2, txt = String(Math.round(mm));
      if (Math.abs(p1 - p0) < txt.length * 6.2 + 6) return "";
      return vertical ? `<text class="dim-t" transform="translate(${at - 4} ${mid}) rotate(-90)" text-anchor="middle">${txt}</text>`
        : `<text class="dim-t" x="${mid}" y="${at - 4}" text-anchor="middle">${txt}</text>`;
    };
    const [o, b] = fixed, n = axes.length - 1;
    d += line(pts[0], pts[n], o) + mark(pts[0], o) + mark(pts[n], o);
    t += label(pts[0], pts[n], o, Math.abs(axes[n].pos - axes[0].pos));
    d += line(pts[0], pts[n], b);
    for (let k = 0; k <= n; k++) {
      d += mark(pts[k], b);
      if (k) t += label(pts[k - 1], pts[k], b, Math.abs(axes[k].pos - axes[k - 1].pos));
    }
  };
  row(g.v, [yOverall, yBays], false);
  row([...g.h].reverse(), [xOverall, xBays], true);
  return `<path class="dim-l" d="${d}"/>${t}`;
}

/* ------------------------------------------------------------------ measuring */

/* Object snap points of the drawing: the ends and the midpoints of every wall, column, stair, door and window line. */
function snapPoints() {
  if (S.snapPts && S.snapPts.plan === lvl().plan_id) return S.snapPts;
  const data = S.drawings[lvl().plan_id], ends = [], mids = [];
  for (const grp of ["wall", "column", "stair", "door", "window"]) {
    for (const f of data.groups[grp] || []) {
      for (let k = 0; k < f.length - 1; k += 2) {
        ends.push(f[k], f[k + 1]);
        if (k + 3 < f.length) mids.push((f[k] + f[k + 2]) / 2, (f[k + 1] + f[k + 3]) / 2);
      }
    }
  }
  S.snapPts = { plan: lvl().plan_id, xy: Float64Array.from(ends), mid: Float64Array.from(mids) };
  return S.snapPts;
}

function setOsnap(on) {
  S.osnap = !!on;
  try { localStorage.setItem("oracle.osnap", S.osnap ? "1" : "0"); } catch { /* per-viewer nicety only */ }
  const b = $("#osnapBtn");
  if (b) b.classList.toggle("active", S.osnap);
  if (S.step === "ga") {
    const hint = $("#toolHint");
    hint.textContent = S.osnap ? "Osnap on (F3)" : "Osnap off (F3)";
    clearTimeout(S.hintTimer);
    S.hintTimer = setTimeout(() => { hint.textContent = ""; }, 2000);
  }
}

/* The nearest object snap to the cursor, or null: grid intersections and column centres first, then the
   drawing's endpoints and midpoints. kind: "int" | "cen" | "end" | "mid". */
function osnapAt(px, py) {
  if (!S.osnap) return null;
  const g = grid(), r = res();
  let best = null;
  const consider = (x, y, what, kind, reach) => {
    const [sx, sy] = toScreen(x, y), dd = Math.hypot(sx - px, sy - py);
    if (dd <= reach && (!best || dd < best.dd)) best = { x, y, what, kind, dd };
  };
  for (let i = 0; i < g.v.length; i++) for (let j = 0; j < g.h.length; j++) consider(g.v[i].pos, g.h[j].pos, ref(i, j), "int", 12);
  if (r && S.layers.cols) for (const c of r.columns) consider(c.x, c.y, c.id, "cen", 12);
  if (!best && S.layers.arch && S.drawings[lvl().plan_id]) {
    const sp = snapPoints();
    for (let k = 0; k < sp.xy.length; k += 2) consider(sp.xy[k], sp.xy[k + 1], "endpoint", "end", 10);
    for (let k = 0; k < sp.mid.length; k += 2) consider(sp.mid[k], sp.mid[k + 1], "midpoint", "mid", 10);
  }
  return best;
}

/* The CAD marker for a snap: square endpoint, triangle midpoint, cross intersection, circle centre. */
function snapMarker(kind, x, y) {
  const s = 6;
  if (kind === "mid") return `<path class="m-snap" d="M${x} ${y - s - 1}L${x + s + 1} ${y + s}L${x - s - 1} ${y + s}Z"/>`;
  if (kind === "int") return `<path class="m-snap" d="M${x - s} ${y - s}L${x + s} ${y + s}M${x + s} ${y - s}L${x - s} ${y + s}" style="fill:none;stroke-width:2"/>`;
  if (kind === "cen") return `<circle class="m-snap" cx="${x}" cy="${y}" r="${s}"/>`;
  return `<rect class="m-snap" x="${x - s}" y="${y - s}" width="${2 * s}" height="${2 * s}"/>`;
}

/* The point under the cursor for measuring, with object snap. */
function measurePoint(px, py, straight) {
  const m = S.measure, best = osnapAt(px, py);
  let [x, y] = best ? [best.x, best.y] : toWorld(px, py);
  if (straight && m && m.a && !m.b) {
    if (Math.abs(x - m.a[0]) > Math.abs(y - m.a[1])) y = m.a[1]; else x = m.a[0];
    return { p: [x, y], what: null, snapped: false };
  }
  return { p: [x, y], what: best ? best.what : null, snapped: !!best, kind: best && best.kind };
}

function drawMeasure() {
  const el = $("#measureLayer"), m = S.measure;
  if (S.tool !== "measure" || !m) { el.innerHTML = ""; return; }
  let h = "";
  if (m.hover && !m.b) {
    const [hx, hy] = toScreen(...m.hover.p);
    h += m.hover.snapped ? snapMarker(m.hover.kind, hx, hy) : `<circle class="m-dot" cx="${hx}" cy="${hy}" r="3"/>`;
  }
  const end = m.a ? (m.b || (m.hover && m.hover.p)) : null;
  if (m.a && end) {
    const [ax, ay] = toScreen(...m.a), [bx, by] = toScreen(...end);
    const dx = end[0] - m.a[0], dy = end[1] - m.a[1], dist = Math.hypot(dx, dy);
    const n = (v) => Math.round(v).toLocaleString("en-GB");
    h += `<line class="m-line${m.b ? "" : " live"}" x1="${ax}" y1="${ay}" x2="${bx}" y2="${by}"/>`;
    h += `<circle class="m-end" cx="${ax}" cy="${ay}" r="4"/><circle class="m-end" cx="${bx}" cy="${by}" r="4"/>`;
    const main = `${n(dist)} mm`, sub = `Δx ${n(Math.abs(dx))} · Δy ${n(Math.abs(dy))}`;
    const bWhat = m.b ? m.bWhat : m.hover && m.hover.what;
    const third = m.aWhat && bWhat ? `${m.aWhat} → ${bWhat}` : "";
    const w = Math.max(main.length * 8.4, sub.length * 6.4, third.length * 6.4) + 18, hgt = third ? 56 : 40;
    const lx = Math.min((ax + bx) / 2 + 12, $("#canvas").clientWidth - w - 8), ly = Math.max((ay + by) / 2 - hgt - 8, 8);
    h += `<g class="m-label" transform="translate(${lx} ${ly})"><rect width="${w}" height="${hgt}" rx="7"/>
      <text x="9" y="17" class="m-main">${main}</text><text x="9" y="33" class="m-sub">${sub}</text>${third ? `<text x="9" y="49" class="m-sub">${esc(third)}</text>` : ""}</g>`;
  }
  el.innerHTML = h;
}

function drawScale() {
  const s = S.view.s;
  const nice = [500, 1000, 2000, 5000, 10000, 20000, 50000];
  const mm = nice.find((n) => n * s >= 60) || 50000;
  $("#scaleBar").innerHTML = `<b style="width:${Math.round(mm * s)}px"></b>${mm >= 1000 ? mm / 1000 + " m" : mm + " mm"}`;
}

function updateEmpty() {
  const show = S.snap && !S.snap.has_ga && !S.dismissEmpty;
  $("#gaEmpty").hidden = !show;
  if (show && !S.job) renderEmptyCard();
}

function renderEmptyCard() {
  const ai = S.status && S.status.ai;
  $("#genBtn").disabled = !ai;
  $("#genBtn").textContent = ai ? "Generate the GA" : "Claude is not connected";
  $("#genBtn").title = ai ? "" : "Add ANTHROPIC_API_KEY to the .env file in the Oracle folder, then restart Studio.";
}

/* ------------------------------------------------------------------ GA: interaction */

function nearestNode(px, py, maxPx = 16) {
  const g = grid();
  let best = null;
  for (let i = 0; i < g.v.length; i++) for (let j = 0; j < g.h.length; j++) {
    const [x, y] = toScreen(g.v[i].pos, g.h[j].pos);
    const d = Math.hypot(x - px, y - py);
    if (d <= maxPx && (!best || d < best.d)) best = { i, j, d };
  }
  return best;
}

function nearestSegment(px, py, maxPx = 10) {
  const g = grid();
  const [wx, wy] = toWorld(px, py);
  let best = null;
  for (let i = 0; i < g.v.length; i++) {
    const dx = Math.abs(toScreen(g.v[i].pos, 0)[0] - px);
    if (dx > maxPx) continue;
    for (let j = 0; j < g.h.length - 1; j++) if (wy >= g.h[j].pos && wy <= g.h[j + 1].pos && (!best || dx < best.d)) best = { a: [i, j], b: [i, j + 1], d: dx };
  }
  for (let j = 0; j < g.h.length; j++) {
    const dy = Math.abs(toScreen(0, g.h[j].pos)[1] - py);
    if (dy > maxPx) continue;
    for (let i = 0; i < g.v.length - 1; i++) if (wx >= g.v[i].pos && wx <= g.v[i + 1].pos && (!best || dy < best.d)) best = { a: [i, j], b: [i + 1, j], d: dy };
  }
  return best;
}

function bayAt(px, py) {
  const g = grid(), [x, y] = toWorld(px, py);
  let i = -1, j = -1;
  for (let k = 0; k < g.v.length - 1; k++) if (x >= g.v[k].pos && x <= g.v[k + 1].pos) i = k;
  for (let k = 0; k < g.h.length - 1; k++) if (y >= g.h[k].pos && y <= g.h[k + 1].pos) j = k;
  return i >= 0 && j >= 0 ? [i, j] : null;
}

function setTool(t) {
  S.tool = t;
  $$("#toolbar [data-tool]").forEach((b) => b.classList.toggle("active", b.dataset.tool === t));
  const c = $("#canvas");
  c.className.baseVal = `canvas tool-${t}`;
  const hints = {
    select: "Click anything to see its details. Drag to pan, scroll to zoom.",
    column: "Click a grid intersection to add or remove a column.",
    beam: "Click a grid segment to add or remove a beam, or drag from one intersection to another along a grid line.",
    slab: "Click a bay to add or remove slab, or drag across several bays to fill them.",
    erase: "Click a column, beam or slab to remove it.",
    measure: "Click two points to measure. Snaps to grid intersections, columns and wall corners. Shift keeps it straight; Esc clears.",
    grid: "Click a grid line or its bubble to rename or delete it. Click anywhere else to add a new line (Osnap picks wall ends and midpoints).",
  };
  const hint = $("#toolHint");
  hint.textContent = hints[t] || "";
  clearTimeout(S.hintTimer);
  S.hintTimer = setTimeout(() => { hint.textContent = ""; }, 6000);
  $("#lPreview").innerHTML = "";
  if (t !== "measure") S.measure = null;
  if (t !== "grid") closeGridPop();
  drawMeasure();
}

async function edit(body) {
  try {
    setSnap(await api("POST", "/api/ga/edit", { level: lvl().plan_id, ...body }));
    S.dismissEmpty = true;
    drawGA(); drawScreen(); renderRail(); renderSide(); updateEmpty();
  } catch (e) { toast(e.message, true); }
}

function bindCanvas() {
  const svg = $("#canvas"), tip = $("#tooltip");
  const pos = (e) => { const r = svg.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  let spaceDown = false;
  window.addEventListener("keydown", (e) => { if (e.code === "Space" && document.activeElement === svg) { spaceDown = true; e.preventDefault(); } });
  window.addEventListener("keyup", (e) => { if (e.code === "Space") spaceDown = false; });

  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const [px, py] = pos(e);
    const [wx, wy] = toWorld(px, py);
    const k = Math.exp(-e.deltaY * 0.0015);
    S.view.s = Math.min(Math.max(S.view.s * k, 0.002), 2);
    S.view.tx = px - wx * S.view.s;
    S.view.ty = py + wy * S.view.s;
    S.moved = true;
    applyView();
  }, { passive: false });

  svg.addEventListener("pointerdown", (e) => {
    if (!grid()) return;
    svg.focus();
    const [px, py] = pos(e);
    const panning = e.button === 1 || spaceDown || S.tool === "measure" || (S.tool === "select" && !e.target.dataset.kind);
    if (panning) { S.drag = { pan: true, px, py, tx: S.view.tx, ty: S.view.ty, moved: false }; svg.classList.add("panning"); svg.setPointerCapture(e.pointerId); return; }
    if (e.button !== 0) return;
    if (S.tool === "beam") { const n = nearestNode(px, py, 14); S.drag = { beam: true, start: n, px, py, moved: false }; }
    else if (S.tool === "slab") { const b = bayAt(px, py); S.drag = { slab: true, start: b, cur: b, px, py, moved: false }; }
    else S.drag = { click: true, px, py, target: e.target };
    svg.setPointerCapture(e.pointerId);
  });

  svg.addEventListener("pointermove", (e) => {
    if (!grid()) return;
    const [px, py] = pos(e);
    const d = S.drag;
    if (d && Math.hypot(px - d.px, py - d.py) > 4) d.moved = true;
    if (d && d.pan) { S.view.tx = d.tx + (px - d.px); S.view.ty = d.ty + (py - d.py); S.moved = true; applyView(); return; }
    const pv = $("#lPreview");
    const g = grid();
    tip.style.display = "none";
    if (S.tool === "measure") {
      S.measure = S.measure || {};
      S.measure.hover = measurePoint(px, py, e.shiftKey);
      drawMeasure();
      if (S.measure.hover.what && !S.measure.a) showTip(px, py, S.measure.hover.what);
      return;
    }
    if (S.tool === "grid") {
      const f = gridFrame(), on = axisAt(px, py);
      if (on) {
        $("#measureLayer").innerHTML = "";
        pv.innerHTML = on.orient === "V" ? `<path class="hover-grid on" d="M${on.pos} ${f.y0 - f.m * 0.72}L${on.pos} ${f.y1 + f.m * 0.72}"/>`
          : `<path class="hover-grid on" d="M${f.x0 - f.m * 0.72} ${on.pos}L${f.x1 + f.m * 0.72} ${on.pos}"/>`;
        showTip(px, py, `Grid line ${on.label}: click to rename or delete it`);
        return;
      }
      const hit = osnapAt(px, py);
      const [wx, wy] = hit ? [hit.x, hit.y] : gridSnap(toWorld(px, py));
      $("#measureLayer").innerHTML = hit ? snapMarker(hit.kind, ...toScreen(wx, wy)) : "";
      pv.innerHTML = `<path class="hover-grid" d="M${wx} ${f.y0 - f.m * 0.72}L${wx} ${f.y1 + f.m * 0.72}M${f.x0 - f.m * 0.72} ${wy}L${f.x1 + f.m * 0.72} ${wy}"/>`;
      const v = nearestAxis(g.v, wx), h = nearestAxis(g.h, wy);
      showTip(px, py, `${hit ? hit.what + " · " : ""}${v.label} ${fmtOff(wx - v.pos)} · ${h.label} ${fmtOff(wy - h.pos)}`);
      return;
    }
    if (S.tool === "column") {
      const n = nearestNode(px, py);
      pv.innerHTML = n ? `<circle class="hover-node" cx="${g.v[n.i].pos}" cy="${g.h[n.j].pos}" r="${9 / S.view.s}"/>` : "";
      if (n) showTip(px, py, ref(n.i, n.j));
    } else if (S.tool === "beam") {
      if (d && d.beam && d.start && d.moved) {
        const n = nearestNode(px, py, 30);
        const ok = n && (n.i === d.start.i || n.j === d.start.j) && !(n.i === d.start.i && n.j === d.start.j);
        const a = [g.v[d.start.i].pos, g.h[d.start.j].pos];
        const b = ok ? [g.v[n.i].pos, g.h[n.j].pos] : toWorld(px, py);
        pv.innerHTML = `<line class="hover-seg" style="opacity:${ok ? .8 : .3}" x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}"/>`;
        if (ok) showTip(px, py, `${ref(d.start.i, d.start.j)} → ${ref(n.i, n.j)}`);
      } else {
        const sg = nearestSegment(px, py);
        pv.innerHTML = sg ? `<line class="hover-seg" x1="${g.v[sg.a[0]].pos}" y1="${g.h[sg.a[1]].pos}" x2="${g.v[sg.b[0]].pos}" y2="${g.h[sg.b[1]].pos}"/>` : "";
        if (sg) showTip(px, py, `${ref(...sg.a)} – ${ref(...sg.b)}`);
      }
    } else if (S.tool === "slab") {
      const b = bayAt(px, py);
      if (d && d.slab && d.start && b) d.cur = b;
      const [a, c] = d && d.slab && d.start && d.cur ? [d.start, d.cur] : b ? [b, b] : [null, null];
      if (a) {
        const i0 = Math.min(a[0], c[0]), i1 = Math.max(a[0], c[0]) + 1, j0 = Math.min(a[1], c[1]), j1 = Math.max(a[1], c[1]) + 1;
        pv.innerHTML = `<rect class="hover-bay" x="${g.v[i0].pos}" y="${g.h[j0].pos}" width="${g.v[i1].pos - g.v[i0].pos}" height="${g.h[j1].pos - g.h[j0].pos}"/>`;
        showTip(px, py, i1 - i0 === 1 && j1 - j0 === 1 ? `Bay ${bayName(a[0], a[1])}` : `${(i1 - i0) * (j1 - j0)} bays`);
      } else pv.innerHTML = "";
    } else {
      pv.innerHTML = "";
      const t = e.target.dataset && e.target.dataset.kind ? e.target : null;
      if (t) {
        const r = res();
        const o = t.dataset.kind === "col" ? r.columns.find((c) => c.id === t.dataset.id) : t.dataset.kind === "beam" ? r.beams.find((b) => b.id === t.dataset.id) : r.slabs.find((s) => s.id === t.dataset.id);
        if (o) showTip(px, py, t.dataset.kind === "col" ? `${o.id} at ${o.ref} · ${o.section.join("×")}` : t.dataset.kind === "beam" ? `${o.id} · ${o.from}–${o.to} · ${(o.span / 1000).toFixed(1)} m · ${o.section.join("×")}` : `${o.id} · ${o.thickness} mm ${o.type}`);
      }
    }
  });

  function showTip(px, py, text) { tip.textContent = text; tip.style.left = px + 14 + "px"; tip.style.top = py + 12 + "px"; tip.style.display = "block"; }

  svg.addEventListener("pointerleave", () => { tip.style.display = "none"; if (!S.drag) $("#lPreview").innerHTML = ""; if (S.measure) { S.measure.hover = null; drawMeasure(); } if (S.tool === "grid") $("#measureLayer").innerHTML = ""; });

  svg.addEventListener("pointerup", async (e) => {
    const d = S.drag;
    S.drag = null;
    svg.classList.remove("panning");
    if (!d || !grid()) return;
    const [px, py] = pos(e);
    $("#lPreview").innerHTML = "";
    if (d.pan && !d.moved && S.tool === "measure" && e.button === 0) {
      const hit = measurePoint(px, py, e.shiftKey);
      const m = S.measure || {};
      if (!m.a || m.b) S.measure = { a: hit.p, aWhat: hit.what, hover: hit };
      else { m.b = hit.p; m.bWhat = hit.what; }
      drawMeasure();
      return;
    }
    if (d.pan) { if (!d.moved && S.tool === "select") { S.sel = null; drawSelection(); renderSide(); } return; }
    if (S.tool === "grid") {
      if (d.moved) return;
      const on = axisAt(px, py);
      if (on) { openAxisPop(on, e.clientX, e.clientY); return; }
      const hit = osnapAt(px, py);
      openGridPop(hit ? [hit.x, hit.y] : gridSnap(toWorld(px, py)), e.clientX, e.clientY);
      return;
    }
    if (S.tool === "column") { const n = nearestNode(px, py); if (n) edit({ op: "column", ref: ref(n.i, n.j) }); return; }
    if (S.tool === "beam") {
      if (d.moved && d.start) {
        const n = nearestNode(px, py, 30);
        if (n && (n.i === d.start.i || n.j === d.start.j) && !(n.i === d.start.i && n.j === d.start.j)) edit({ op: "beam", from: ref(d.start.i, d.start.j), to: ref(n.i, n.j) });
      } else {
        const sg = nearestSegment(px, py);
        if (sg) edit({ op: "beam", from: ref(...sg.a), to: ref(...sg.b) });
      }
      return;
    }
    if (S.tool === "slab") {
      if (d.start && d.cur && d.moved && (d.start[0] !== d.cur[0] || d.start[1] !== d.cur[1])) {
        const i0 = Math.min(d.start[0], d.cur[0]), i1 = Math.max(d.start[0], d.cur[0]) + 1, j0 = Math.min(d.start[1], d.cur[1]), j1 = Math.max(d.start[1], d.cur[1]) + 1;
        edit({ op: "slab_rect", from: ref(i0, j0), to: ref(i1, j1), on: true });
      } else { const b = bayAt(px, py); if (b) edit({ op: "slab", bay: bayName(b[0], b[1]) }); }
      return;
    }
    const t = d.target && d.target.dataset && d.target.dataset.kind ? d.target : null;
    if (!t) return;
    const r = res();
    if (S.tool === "erase") {
      if (t.dataset.kind === "slab") { const s = r.slabs.find((x) => x.id === t.dataset.id); edit({ op: "delete", key: `slab:${s.id}`, bays: s.bays }); }
      else if (t.dataset.kind === "opening") edit({ op: "opening", bay: t.dataset.id, kind: null });
      else edit({ op: "delete", key: t.dataset.key });
      return;
    }
    select({ kind: t.dataset.kind, id: t.dataset.id, key: t.dataset.key, level: S.level });
  });

  svg.addEventListener("dblclick", () => { if (S.tool === "select") { fitView(); applyView(); } });
  new ResizeObserver(() => { if (S.step === "ga" && S.snap && S.snap.levels.length && S.drawings[lvl().plan_id]) { if (!S.moved) fitView(); applyView(); } }).observe(svg);
}

function select(sel, zoom) {
  S.sel = sel;
  drawSelection();
  setTab("details");
  if (zoom) {
    const o = findSel(sel);
    if (o) {
      const at = sel.kind === "col" ? [o.x, o.y] : sel.kind === "beam" ? [(o.a[0] + o.b[0]) / 2, (o.a[1] + o.b[1]) / 2] : o.at;
      zoomTo(at);
    }
  }
}

function zoomTo([x, y], scale) {
  S.moved = true;
  const svg = $("#canvas");
  const s = scale || Math.max(S.view.s, 0.045);
  S.view.s = s;
  S.view.tx = svg.clientWidth / 2 - x * s;
  S.view.ty = svg.clientHeight / 2 + y * s;
  applyView();
  const f = $("#lSel");
  const ring = document.createElementNS(NS, "circle");
  ring.setAttribute("class", "flash"); ring.setAttribute("cx", x); ring.setAttribute("cy", y); ring.setAttribute("r", 900);
  ring.style.vectorEffect = "non-scaling-stroke";
  f.appendChild(ring);
  setTimeout(() => ring.remove(), 1700);
}

function focusIssue(k) {
  const it = res().issues[k];
  if (!it) return;
  if (it.at) zoomTo(it.at);
  if (it.element) {
    const r = res();
    const kind = r.columns.some((c) => c.id === it.element) ? "col" : r.beams.some((b) => b.id === it.element) ? "beam" : r.slabs.some((s) => s.id === it.element) ? "slab" : null;
    if (kind) { const o = kind === "col" ? r.columns.find((c) => c.id === it.element) : kind === "beam" ? r.beams.find((b) => b.id === it.element) : null; S.sel = { kind, id: it.element, key: o && o.key, level: S.level }; drawSelection(); }
  }
}

/* ------------------------------------------------------------------ side panel */

function setTab(t) {
  S.tab = t;
  $$("#sideTabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === t));
  $$(".side .tab-body").forEach((b) => b.classList.toggle("active", b.id === `tab-${t}`));
  renderSide();
}

function renderSide() {
  const r = res();
  const errs = r ? r.counts.errors : 0, warns = r ? r.counts.warnings : 0;
  const cc = $("#checkCount");
  cc.textContent = errs || warns || "";
  cc.className = errs ? "" : "warn";
  if (S.tab === "assistant") renderChat();
  if (S.tab === "checks") renderChecks();
  if (S.tab === "schedule") renderSchedule();
  if (S.tab === "details") renderDetails();
}

function renderChat(thinking) {
  const chat = $("#chat");
  const msgs = (S.snap && S.snap.chat) || [];
  let h = "";
  if (!msgs.length && !thinking) {
    h = `<div class="msg ai"><div class="who">Claude</div>${S.snap && S.snap.has_ga ? "Ask me to change anything: move or remove columns, add beams under walls, change bay sizes, or explain a decision." : "Once there is a GA, I can change it for you or explain it. Start with “Generate the GA”."}</div>`;
  }
  const isScheme = (m, k) => m.kind === "scheme" || (m.role === "ai" && k === msgs.findIndex((x) => x.role === "ai"));
  let current = -1;
  msgs.forEach((m, k) => { if (isScheme(m, k)) current = k; });
  msgs.forEach((m, k) => {
    const scheme = isScheme(m, k), old = scheme && k !== current;
    const label = scheme ? (old ? "Earlier scheme (replaced)" : "Claude’s scheme") : "Claude";
    h += `<div class="msg ${m.role}${scheme && !old ? " summary" : ""}${old ? " old" : ""}">${m.role === "ai" ? `<div class="who">${label}</div>` : ""}${esc(m.text)}</div>`;
  });
  if (thinking) {
    h += `<div class="thinking"><div class="who"><span class="dots"><i></i><i></i><i></i></span>${esc(thinking.stage)}<span class="el">${fmtTime(thinking.elapsed)}</span></div>
      ${thinking.text ? `<div class="txt">${esc(thinking.text)}</div>` : ""}</div>`;
  }
  chat.innerHTML = h;
  chat.scrollTop = chat.scrollHeight;
  const r = res();
  const chips = [];
  if (r && r.counts.errors) chips.push("Fix the errors Oracle found");
  if (r && r.issues.some((i) => i.message.includes("stands free"))) chips.push("Move columns out of rooms and open spaces");
  if (r && r.issues.some((i) => i.message.includes("wall above"))) chips.push("Add beams under the walls above");
  if (r && r.beams.some((b) => b.span > 6000)) chips.push("Keep beam spans under 6 m");
  if (S.snap && S.snap.has_ga) chips.push("Why did you place the columns this way?");
  $("#chips").innerHTML = S.job ? "" : chips.slice(0, 4).map((c) => `<button class="chip">${esc(c)}</button>`).join("");
  $$("#chips .chip").forEach((c) => c.onclick = () => { $("#chatInput").value = c.textContent; $("#chatInput").focus(); });
  const agent = !!(window.agentBusy && window.agentBusy());          // the Oracle Agent is working on the project
  const busy = !!S.job || agent;
  $("#sendBtn").disabled = busy || !(S.status && S.status.ai);
  $("#chatInput").disabled = busy;
  $("#chatInput").placeholder = agent ? "The Oracle Agent is working on this project: chat is paused until it finishes."
                                      : "Ask Claude to change the GA, e.g. “remove the columns in the courtyard veranda”";
}

const fmtTime = (s) => { s = Math.round(s || 0); return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`; };

function renderChecks() {
  const r = res(), el = $("#checks");
  if (!r) { el.innerHTML = ""; return; }
  if (!r.issues.length) {
    el.innerHTML = r.columns.length ? `<div class="all-good"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></svg><p><b>No problems found</b><br><span class="muted">on the ${esc(lvl().name.toLowerCase())} framing.</span></p></div>`
      : `<p class="muted">Nothing to check yet.</p>`;
    return;
  }
  const groups = [["error", "Must fix"], ["warning", "Worth checking"], ["info", "For information"]];
  el.innerHTML = groups.map(([sev, title]) => {
    const items = r.issues.map((it, k) => [it, k]).filter(([it]) => it.severity === sev);
    if (!items.length) return "";
    return `<div class="group-h">${title} (${items.length})</div>` + items.map(([it, k]) =>
      `<div class="issue ${sev}" data-k="${k}"><span class="ic">${sev === "error" ? "!" : sev === "warning" ? "!" : "i"}</span><div class="m">${esc(it.message)}</div></div>`).join("");
  }).join("");
  $$(".issue", el).forEach((d) => d.onclick = () => focusIssue(+d.dataset.k));
}

function renderSchedule() {
  const r = res(), el = $("#schedule");
  if (!r) { el.innerHTML = ""; return; }
  const src = (x) => x.source === "engineer" ? `<span class="eng" title="Placed by you">you</span>` : x.source === "ai" ? "Claude" : "";
  const sized = (x) => x.sized === "initial" ? x.section.join("×")
    : `<span class="eng" title="${x.sized === "design" ? "Enlarged by the design" : "Set by you"}">${x.section.join("×")}</span>`;
  const sel = (kind, id) => S.sel && S.sel.kind === kind && S.sel.id === id ? "sel" : "";
  el.innerHTML = `
    <div class="sched-h"><h4>Columns</h4><span class="muted small">${r.columns.length}</span></div>
    <table class="sched"><thead><tr><th>Mark</th><th>Grid</th><th>Size</th><th>Load</th><th>By</th></tr></thead><tbody>
    ${r.columns.map((c) => `<tr class="${sel("col", c.id)}" data-kind="col" data-id="${c.id}" data-key="${esc(c.key)}"><td><b>${c.id}</b></td><td>${esc(c.ref)}</td><td>${sized(c)}</td><td>${c.load_kn} kN</td><td>${src(c)}</td></tr>`).join("")}</tbody></table>
    <div class="sched-h"><h4>Beams</h4><span class="muted small">${r.beams.length}</span></div>
    <table class="sched"><thead><tr><th>Mark</th><th>From – to</th><th>Span</th><th>Size</th><th>By</th></tr></thead><tbody>
    ${r.beams.map((b) => `<tr class="${sel("beam", b.id)}" data-kind="beam" data-id="${b.id}" data-key="${esc(b.key)}"><td><b>${b.id}</b></td><td>${esc(b.from)} – ${esc(b.to)}</td><td>${(b.span / 1000).toFixed(2)} m</td><td>${sized(b)}</td><td>${src(b)}</td></tr>`).join("")}</tbody></table>
    <div class="sched-h"><h4>Slab panels</h4><span class="muted small">${r.slabs.length}</span></div>
    <table class="sched"><thead><tr><th>Mark</th><th>Spans</th><th>Type</th><th>Thick</th></tr></thead><tbody>
    ${r.slabs.map((s) => `<tr class="${sel("slab", s.id)}" data-kind="slab" data-id="${s.id}"><td><b>${s.id}</b></td><td>${(s.lx / 1000).toFixed(1)} × ${(s.ly / 1000).toFixed(1)} m</td><td>${s.type}</td><td>${s.thickness}</td></tr>`).join("")}</tbody></table>
    <p class="muted small">Every member starts at the standard initial size (columns 225×225, beams 225×450, roof beams 225×300, slabs 150). The Design step confirms or enlarges them; blue sizes were changed by the design or by you. Click an element and use Details to change a size.</p>`;
  $$("tbody tr", el).forEach((tr) => tr.onclick = () => select({ kind: tr.dataset.kind, id: tr.dataset.id, key: tr.dataset.key, level: S.level }, true));
}

function renderDetails() {
  const el = $("#details");
  const o = S.sel && S.sel.level === S.level ? findSel(S.sel) : null;
  if (!o) {
    el.innerHTML = `<div class="details"><div class="empty-d">Select a column, beam or slab on the drawing (Select tool) or in the Schedule to see why it is there and change its size.</div></div>`;
    return;
  }
  const r = res();
  if (S.sel.kind === "opening") { renderOpening(el, o); return; }
  const related = r.issues.filter((i) => i.element === o.id);
  const by = o.source === "engineer" ? "You" : o.source === "ai" ? "Claude" : o.source === "drawing" ? "The existing GA" : "";
  const opts = (vals, cur, label = (v) => v) => [...new Set([...vals, cur])].sort((a, b) => a - b)
    .map((v) => `<option value="${v}" ${v === cur ? "selected" : ""}>${label(v)}</option>`).join("");
  const colLong = (b) => { const out = []; for (let h = b; h <= 4 * b; h += b === 225 ? 75 : 50) out.push(h); return b === 225 ? [225, 300, 350, 450] : out; };      // 225 wide stops at 450, then the column widens
  const sizeEdit = (key, sec, sized, one) => `
    <div class="size-edit">${one ? `<input type="number" id="szH" value="${sec[1]}" min="100" max="400" step="25"> mm`
      : key.startsWith("beam:") ? `<select id="szB" title="Width: widen only when no depth up to 750 works">${opts([225, 250, 300, 350], sec[0])}</select><span class="x">×</span>
        <select id="szH" title="Depth">${opts([300, 450, 600, 750, 900], sec[1], (v) => v === 900 ? "900 (last resort)" : v)}</select> mm`
      : `<select id="szW" title="Width (the short side)">${opts([225, 250, 300, 350, 400, 450, 500, 550, 600], Math.min(...sec))}</select><span class="x">×</span>
        <select id="szL" title="Length (the long side), at most four times the width">${opts(colLong(Math.min(...sec)), Math.max(...sec))}</select>
        <select id="szAx" title="Which way the long side lies"><option value="x" ${sec[0] >= sec[1] ? "selected" : ""}>along x</option><option value="y" ${sec[0] < sec[1] ? "selected" : ""}>along y</option></select>`}
      <button class="btn small" id="szSave">Set</button>
      ${sized !== "initial" ? `<button class="btn link small" id="szReset">Back to the initial size</button>` : ""}</div>
    <div class="small muted" style="margin-top:4px">${sized === "engineer" ? "Size set by you." : sized === "design" ? "Enlarged by the design."
      : "Standard initial size. The Design step confirms it or enlarges it."}</div>`;
  let body = "";
  if (S.sel.kind === "col") {
    body = `<div class="kind">Column</div><h2>${o.id}</h2>
      <dl><dt>Grid</dt><dd>${esc(o.ref)}</dd><dt>Axial load</dt><dd>${o.load_kn} kN (estimate; the Design step uses STAAD's)</dd>
      <dt>Below</dt><dd>${S.level === 0 ? "Foundation" : o.stacked ? "Continues the column below" : '<b style="color:var(--warn)">No column below: needs a transfer</b>'}</dd>
      <dt>Placed by</dt><dd>${by}</dd><dt>Size</dt><dd>${sizeEdit(o.key, o.section, o.sized)}</dd>
      <dt>Position</dt><dd>${o.offset && (o.offset[0] || o.offset[1]) ? `Off the grid by ${[o.offset[0] ? `${Math.abs(o.offset[0])} mm ${o.offset[0] > 0 ? "right" : "left"}` : "", o.offset[1] ? `${Math.abs(o.offset[1])} mm ${o.offset[1] > 0 ? "up" : "down"}` : ""].filter(Boolean).join(" and ")}, so its faces line up with the walls (an eccentric column; STAAD models the offset)` : "Centred on the grid"}</dd></dl>`;
  } else if (S.sel.kind === "beam") {
    body = `<div class="kind">Beam</div><h2>${o.id}</h2>
      <dl><dt>Runs</dt><dd>${esc(o.from)} to ${esc(o.to)}</dd><dt>Span</dt><dd>${(o.span / 1000).toFixed(2)} m, ${o.continuous ? "continuous" : "single span"}</dd>
      <dt>Ends</dt><dd>${esc(o.from)} ${o.cont_a ? "continuous" : "pinned"}, ${esc(o.to)} ${o.cont_b ? "continuous" : "pinned"}</dd>
      <dt>Placed by</dt><dd>${by}</dd><dt>Size</dt><dd>${sizeEdit(o.key, o.section, o.sized)}</dd></dl>`;
  } else {
    body = `<div class="kind">Slab panel</div><h2>${o.id}</h2>
      <dl><dt>Spans</dt><dd>${(o.lx / 1000).toFixed(2)} × ${(o.ly / 1000).toFixed(2)} m</dd><dt>Spanning</dt><dd>${o.type}</dd>
      <dt>Use</dt><dd><select id="useSel">${[`<option value="">From the plan: ${o.use_from === "plan" || o.use_from === "nearby" ? esc(o.use_label) : o.use_from === "roof" ? "roof" : "not labelled"}</option>`]
        .concat((S.snap.uses || []).filter((u) => u.key !== "default").map((u) => `<option value="${u.key}" ${o.use_from === "engineer" && o.use === u.key ? "selected" : ""}>${esc(u.label)}${u.qk != null ? ` (${u.qk} kN/m²)` : ""}</option>`)).join("")}</select>
        <div class="small muted" style="margin-top:4px">Imposed load ${o.qk != null ? `<b>${o.qk} kN/m²</b>` : o.use === "roof" ? "the roof's (design basis)" : "the design basis default"} (BS 6399-1 Table 1)${o.use_from === "plan" && o.rooms && o.rooms.length ? ` · from “${esc(o.rooms.map((r) => r[1]).join("”, “"))}” in the panel` : ""}${o.use_from === "nearby" && o.rooms && o.rooms.length ? ` · from the nearest room name in sight, “${esc(o.rooms.map((r) => r[1]).join("”, “"))}”: check it` : ""}${o.use_from === "engineer" ? " · set by you" : ""}</div></dd>
      <dt>Bays</dt><dd>${o.bays.length}</dd><dt>Free edges</dt><dd>${o.free_edges.length ? esc(o.free_edges.join(", ")) : "none, beams all round"}</dd>
      <dt>Placed by</dt><dd>${by}</dd><dt>Thickness</dt><dd>${sizeEdit(`slab:${o.id}`, [0, o.thickness], o.thickness === 150 ? "initial" : "engineer", true)}</dd>
      <dt>Opening</dt><dd><button class="btn small" id="toVoid">Mark as void</button> <button class="btn small" id="toStair">Mark as stair</button></dd></dl>`;
  }
  const why = o.reason ? `<div class="why"><b>${o.source === "ai" ? "Claude’s reason" : "Note"}:</b> ${esc(o.reason)}</div>` : "";
  const iss = related.map((i) => `<div class="issue ${i.severity}"><span class="ic">!</span><div class="m">${esc(i.message)}</div></div>`).join("");
  el.innerHTML = `<div class="details">${body}${why}${iss}<div class="acts" style="margin-top:12px">
    <button class="btn small" id="zoomSel">Show on drawing</button><button class="btn small" id="delSel" style="color:var(--err)">Remove</button></div></div>`;
  const key = S.sel.kind === "slab" ? `slab:${o.id}` : o.key;
  if ($("#szW")) $("#szW").onchange = () => {          // the lengths on offer follow the width
    const b = +$("#szW").value, cur = +$("#szL").value;
    $("#szL").innerHTML = opts(colLong(b).filter((h) => h >= b && h <= 4 * b), Math.min(Math.max(cur, b), 4 * b));
  };
  $("#szSave").onclick = () => {
    if ($("#szW")) {
      const b = +$("#szW").value, l = +$("#szL").value;
      edit({ op: "size", key, section: $("#szAx").value === "x" ? [l, b] : [b, l] });
      return;
    }
    const h = +$("#szH").value, b = $("#szB") ? +$("#szB").value : h;
    edit({ op: "size", key, section: [b, h] });
  };
  if ($("#szReset")) $("#szReset").onclick = () => edit({ op: "size", key, section: null });
  if ($("#useSel")) $("#useSel").onchange = () => edit({ op: "slab_use", bays: o.bays, use: $("#useSel").value || null });
  $("#zoomSel").onclick = () => select(S.sel, true);
  $("#delSel").onclick = () => { const s = S.sel; S.sel = null; edit(s.kind === "slab" ? { op: "delete", key: `slab:${o.id}`, bays: o.bays } : { op: "delete", key: o.key }); };
  const markBays = (kind) => { S.sel = null; edit({ op: "opening", bays: o.bays.map(([i, j]) => bayName(i, j)), kind }); };
  if ($("#toVoid")) $("#toVoid").onclick = () => markBays("void");
  if ($("#toStair")) $("#toStair").onclick = () => markBays("stair");
}

/* A void or stairwell: no slab in the bay. The engineer can change which it is, or fill it with slab. */
function renderOpening(el, o) {
  const from = o.source === "drawing" ? "Read from the existing GA" : o.source === "engineer" ? "Marked by you" : "";
  el.innerHTML = `<div class="details"><div class="kind">${o.kind === "stair" ? "Stairwell" : "Void"}</div><h2>${esc(o.bay)}</h2>
    <dl><dt>Bay</dt><dd>${esc(o.bay)}, ${((o.rect[2] - o.rect[0]) / 1000).toFixed(2)} × ${((o.rect[3] - o.rect[1]) / 1000).toFixed(2)} m</dd>
    <dt>Slab</dt><dd>None: ${o.kind === "stair" ? "the staircase is designed and detailed on its own (S-501)" : "an opening in the floor"}</dd>
    ${from ? `<dt>From</dt><dd>${from}</dd>` : ""}</dl>
    ${o.reason ? `<div class="why"><b>Note:</b> ${esc(o.reason)}</div>` : ""}
    <div class="acts" style="margin-top:12px">
      <button class="btn small" id="opSwap">Make it a ${o.kind === "stair" ? "void" : "stair"}</button>
      <button class="btn small" id="opSlab">Fill with slab</button>
      <button class="btn small" id="opClear" style="color:var(--err)">Clear the mark</button></div></div>`;
  const go = (body) => { S.sel = null; edit({ op: "opening", bay: o.bay, ...body }); };
  $("#opSwap").onclick = () => { S.sel = { kind: "opening", id: o.bay, level: S.level }; edit({ op: "opening", bay: o.bay, kind: o.kind === "stair" ? "void" : "stair" }); };
  $("#opSlab").onclick = () => { S.sel = null; edit({ op: "slab", bay: o.bay, on: true }); };
  $("#opClear").onclick = () => go({ kind: null });
}

/* ------------------------------------------------------------------ grid lines of your own */

const fmtOff = (d) => `${d >= 0 ? "+" : "−"} ${Math.abs(Math.round(d)).toLocaleString("en-GB")}`;
const nearestAxis = (axes, v) => axes.reduce((a, b) => (Math.abs(b.pos - v) < Math.abs(a.pos - v) ? b : a));
function gridSnap([x, y]) { return [Math.round(x / 25) * 25, Math.round(y / 25) * 25]; }

function closeGridPop() { const el = $("#gridPop"); if (el) el.hidden = true; $("#lPreview").innerHTML = ""; }

function openGridPop([wx, wy], cx, cy) {
  const g = grid(), el = $("#gridPop");
  const v = nearestAxis(g.v, wx), h = nearestAxis(g.h, wy);
  const added = (S.snap.extra_axes || []);
  const axisOpts = (axes, cur) => axes.map((a) => `<option value="${esc(a.label)}" ${a === cur ? "selected" : ""}>${esc(a.label)}</option>`).join("");
  el.innerHTML = `<h3>Add a grid line</h3>
    <label class="gp-row"><input type="radio" name="gpO" value="V" checked><span>Vertical</span>
      <span class="gp-off"><select id="gpVf">${axisOpts(g.v, v)}</select><input type="number" id="gpVo" step="25" value="${Math.round(wx - v.pos)}"> mm</span></label>
    <label class="gp-row"><input type="radio" name="gpO" value="H"><span>Horizontal</span>
      <span class="gp-off"><select id="gpHf">${axisOpts(g.h, h)}</select><input type="number" id="gpHo" step="25" value="${Math.round(wy - h.pos)}"> mm</span></label>
    <div class="small muted">The distance is from the grid line you pick: + is right (vertical) or up (horizontal).</div>
    <label class="gp-label"><span>Label (optional)</span><input id="gpL" maxlength="6" placeholder="e.g. ${esc(v.label)}a"></label>
    <div class="row-btns" style="justify-content:flex-start"><button class="btn primary small" id="gpAdd">Add grid line</button><button class="btn small" id="gpCancel">Cancel</button></div>
    ${added.length ? `<div class="gp-added"><b>Added in Studio:</b><br>${added.map((a) => `<span>${esc(a.label)} <button class="btn link small" data-rm="${esc(a.label)}">remove</button></span>`).join("")}</div>` : ""}`;
  el.hidden = false;
  const W = window.innerWidth, H = window.innerHeight;
  el.style.left = Math.min(cx + 12, W - 350) + "px";
  el.style.top = Math.min(cy + 12, H - el.offsetHeight - 12) + "px";
  const f = gridFrame();
  const preview = () => {
    const o = el.querySelector("input[name=gpO]:checked").value;
    const at = o === "V" ? g.v.find((a) => a.label === $("#gpVf").value).pos + +$("#gpVo").value
      : g.h.find((a) => a.label === $("#gpHf").value).pos + +$("#gpHo").value;
    $("#lPreview").innerHTML = o === "V" ? `<path class="hover-grid" d="M${at} ${f.y0 - f.m * 0.72}L${at} ${f.y1 + f.m * 0.72}"/>`
      : `<path class="hover-grid" d="M${f.x0 - f.m * 0.72} ${at}L${f.x1 + f.m * 0.72} ${at}"/>`;
  };
  el.querySelectorAll("input, select").forEach((i) => { i.oninput = preview; i.onchange = preview; });
  preview();
  $("#gpCancel").onclick = closeGridPop;
  $("#gpAdd").onclick = async () => {
    const o = el.querySelector("input[name=gpO]:checked").value;
    const body = o === "V" ? { op: "add", from: $("#gpVf").value, offset: +$("#gpVo").value } : { op: "add", from: $("#gpHf").value, offset: +$("#gpHo").value };
    if ($("#gpL").value.trim()) body.label = $("#gpL").value.trim();
    await gridEdit(body);
  };
  el.querySelectorAll("[data-rm]").forEach((b) => b.onclick = () => gridEdit({ op: "remove", label: b.dataset.rm }));
}

/* The grid line under the cursor (on the line or its bubbles), or null. */
function axisAt(px, py, reach = 6) {
  const g = grid();
  let best = null;
  for (const a of g.v) {
    const d = Math.abs(toScreen(a.pos, 0)[0] - px);
    if (d <= reach && (!best || d < best.d)) best = { a, d };
  }
  for (const a of g.h) {
    const d = Math.abs(toScreen(0, a.pos)[1] - py);
    if (d <= reach && (!best || d < best.d)) best = { a, d };
  }
  return best && best.a;
}

function openAxisPop(a, cx, cy) {
  const el = $("#gridPop");
  const extra = (S.snap.extra_axes || []).some((x) => x.label === a.label);
  el.innerHTML = `<h3>Grid line ${esc(a.label)}</h3>
    <div class="small muted">${a.orient === "V" ? "Vertical" : "Horizontal"}, ${extra ? "added in Studio" : "from the drawing"}. Columns, beams and slabs on it keep up with a new name.</div>
    <label class="gp-label"><span>New label</span><input id="gpR" maxlength="6" value="${esc(a.label)}"></label>
    <div class="row-btns" style="justify-content:flex-start"><button class="btn primary small" id="gpRename">Rename</button>
      <button class="btn small danger" id="gpDel">Delete line</button><button class="btn small" id="gpCancel">Cancel</button></div>`;
  el.hidden = false;
  const W = window.innerWidth, H = window.innerHeight;
  el.style.left = Math.min(cx + 12, W - 350) + "px";
  el.style.top = Math.min(cy + 12, H - el.offsetHeight - 12) + "px";
  const inp = $("#gpR");
  inp.focus(); inp.select();
  const rename = () => { const to = inp.value.trim(); if (to && to !== a.label) gridEdit({ op: "rename", label: a.label, to }); else closeGridPop(); };
  inp.onkeydown = (e) => { if (e.key === "Enter") rename(); if (e.key === "Escape") closeGridPop(); };
  $("#gpRename").onclick = rename;
  $("#gpCancel").onclick = closeGridPop;
  $("#gpDel").onclick = () => {
    if (!confirm(`Delete grid line ${a.label}? Beams along it go, and beams and slabs it split are joined again. Undo brings it back.`)) return;
    gridEdit({ op: "remove", label: a.label });
  };
}

async function gridEdit(body) {
  try {
    const r = await api("POST", "/api/grid", body);
    setSnap(r);
    closeGridPop();
    drawGrid(); drawGA(); drawScreen(); renderRail(); renderSide(); updateEmpty();
    toast(body.op === "remove" ? `Deleted grid line ${body.label}.` : body.op === "rename" ? `Renamed grid line ${body.label} to ${body.to}.`
      : `Added grid line ${r.added}. Beams and slabs it crosses are split at it.`);
  } catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------------ Claude */

async function generate(thorough, instruction) {
  const card = $("#gaEmpty .empty-card");
  const original = card.innerHTML;
  const onProgress = (j) => {
    const thinking = { stage: j.stage, elapsed: j.elapsed, text: j.stage.startsWith("Claude is studying") ? j.detail : "" };
    if (!$("#gaEmpty").hidden) {
      card.innerHTML = `<div class="sparkle"><svg viewBox="0 0 24 24"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/></svg></div>
        <h2>${esc(j.stage)}…</h2><p class="muted">${fmtTime(j.elapsed)} · usually 2 to 6 minutes${thorough ? " (longer when taking extra care)" : ""}. You can look around the drawing meanwhile.</p>
        ${thinking.text ? `<div class="thinking" style="text-align:left"><div class="who"><span class="dots"><i></i><i></i><i></i></span>Claude’s notes</div><div class="txt">${esc(thinking.text)}</div></div>` : `<div class="spinner" style="margin:6px auto"></div>`}`;
    }
    if (S.tab === "assistant") renderChat(thinking);
  };
  try {
    setTab("assistant");
    const out = await runJob(api("POST", "/api/ga/generate", { instruction, thorough }), { overlay: false, onProgress });
    card.innerHTML = original; bindEmpty();
    setSnap(out);
    S.dismissEmpty = true;
    renderGA(false);
    toast("The GA is ready. Review the checks, then adjust anything by hand or by asking Claude.");
  } catch (e) {
    card.innerHTML = original; bindEmpty();
    toast(e.message, true);
    renderGA(false);
  }
}

async function sendMessage(text) {
  if (!text.trim()) return;
  S.snap.chat = [...(S.snap.chat || []), { role: "engineer", text }];
  $("#chatInput").value = "";
  renderChat({ stage: "Claude is reading your message", elapsed: 0 });
  try {
    const out = await runJob(api("POST", "/api/ga/message", { text }), {
      overlay: false,
      onProgress: (j) => renderChat({ stage: j.stage, elapsed: j.elapsed, text: j.stage.startsWith("Claude is studying") ? j.detail : "" }),
    });
    setSnap(out);
    drawGA(); drawScreen(); renderRail(); renderSide();
    if (out.changed) toast("Claude updated the GA. Undo (Ctrl+Z) takes it back.");
  } catch (e) {
    toast(e.message, true);
    try { setSnap(await api("GET", "/api/project")); } catch { /* keep what we have */ }
    renderChat();
  }
}

function bindEmpty() {
  $("#genBtn").onclick = () => generate($("#genThorough").checked, $("#genInstruction").value.trim());
  $("#drawOwnBtn").onclick = () => { S.dismissEmpty = true; updateEmpty(); setTool("column"); };
  renderEmptyCard();
}

/* ------------------------------------------------------------------ export */

function renderExport() {
  if (!S.snap) return;
  const ga = S.snap.ga || [];
  const errs = ga.reduce((a, r) => a + r.counts.errors, 0);
  $("#exportLead").innerHTML = S.snap.levels.map((l, k) => { const c = (ga[k] || {}).counts || {};
    return `<b>${esc(l.name)} framing</b>: ${c.columns || 0} columns, ${c.beams || 0} beams, ${c.slabs || 0} slab panels`; }).join("<br>") +
    (errs ? `<br><b style="color:var(--err)">${errs} error${errs === 1 ? "" : "s"} still to fix</b> (see Checks).` : "<br>No errors outstanding.");
  const upd = () => $("#dxfLink").href = `/api/export/dxf?with_architecture=${$("#withArch").checked}`;
  $("#withArch").onchange = upd; upd();
  $("#pngLinks").innerHTML = S.snap.levels.map((l) => `<a class="btn small" href="/api/export/png?plan=${l.plan_id}">${esc(l.name)} framing</a>`).join("");
  $("#calcsBtn").onclick = makeCalcs;
}

/* the design calculation sheets (oracle/studio/calcsheets.py): made as a job, then downloaded */
async function makeCalcs() {
  if (S.job) return;
  const st = $("#calcsState");
  try {
    const r = await runJob(api("POST", "/api/export/calcs"));
    st.innerHTML = `${r.sheets} sheets. ${r.status ? `<b style="color:var(--err)">${esc(r.status)}</b>: every sheet is marked so until the design passes and is current.` : `<b style="color:var(--ok)">Ready for checking and signing.</b>`}
      <div style="margin-top:6px"><a class="btn small" href="/api/export/calcs.pdf?t=${Date.now()}">Download ${esc(r.file)}</a></div>`;
  } catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------------ boot */

function bind() {
  $$("#steps button").forEach((b) => b.onclick = () => setStep(b.dataset.step));
  const dz = $("#dropzone");
  $("#fileInput").onchange = (e) => e.target.files[0] && uploadFile(e.target.files[0]);
  ["dragover", "dragenter"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
  dz.addEventListener("drop", (e) => e.dataTransfer.files[0] && uploadFile(e.dataTransfer.files[0]));
  $("#toGaBtn").onclick = () => setStep("ga");
  ["#importGaBtn", "#importGaBtn2", "#importGaBtn3"].forEach((s) => { if ($(s)) $(s).onclick = importGA; });
  $("#restartBtn").onclick = restartStudio;
  $("#aiDot").onclick = () => { if (S.status && !S.status.ai) { setStep("home"); $("#keyInput").focus(); } };
  $("#connectCard").onsubmit = async (e) => {
    e.preventDefault();
    const btn = $("#keyBtn");
    btn.disabled = true; btn.textContent = "Checking…";
    try {
      await api("POST", "/api/key", { key: $("#keyInput").value });
      $("#keyInput").value = "";
      await refreshStatus();
      renderHome();
      toast("Claude is connected.");
    } catch (err) { toast(err.message, true); }
    finally { btn.disabled = false; btn.textContent = "Connect"; }
  };
  $$("#toolbar [data-tool]").forEach((b) => b.onclick = () => setTool(b.dataset.tool));
  $("#toolbar [data-action=fit]").onclick = () => { fitView(); applyView(); };
  $("#toolbar [data-action=full]").onclick = () => toggleFull("#canvasWrap");
  $("#m3dFull").onclick = () => toggleFull("#m3dWrap");
  $("#sheetFull").onclick = () => toggleFull("#screen-plans .sheet-wrap");
  $("#osnapBtn").onclick = () => setOsnap(!S.osnap);
  setOsnap(S.osnap);
  $$("#sideTabs button").forEach((b) => b.onclick = () => setTab(b.dataset.tab));
  $("#composer").onsubmit = (e) => { e.preventDefault(); if (!S.job) sendMessage($("#chatInput").value); };
  $("#chatInput").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#composer").requestSubmit(); } });
  $("#undoBtn").onclick = () => undoRedo("undo");
  $("#redoBtn").onclick = () => undoRedo("redo");
  $("#regenBtn").onclick = () => {
    if (S.job) return;
    if (S.snap.has_ga && !confirm("Ask Claude for a completely new layout? The current GA is replaced (Undo brings it back).")) return;
    S.dismissEmpty = false;
    S.snap.has_ga = false;
    updateEmpty();
  };
  bindEmpty();
  bindCanvas();
  window.addEventListener("keydown", (e) => {
    if (window.tourOpen && window.tourOpen()) return;
    const typing = /INPUT|TEXTAREA/.test(document.activeElement.tagName);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !typing) { e.preventDefault(); undoRedo(e.shiftKey ? "redo" : "undo"); return; }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y" && !typing) { e.preventDefault(); undoRedo("redo"); return; }
    if (typing || S.step !== "ga" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "F3") { e.preventDefault(); setOsnap(!S.osnap); return; }
    const tools = { v: "select", c: "column", b: "beam", s: "slab", e: "erase", m: "measure", g: "grid" };
    if (tools[e.key.toLowerCase()]) setTool(tools[e.key.toLowerCase()]);
    if (e.key.toLowerCase() === "f") { fitView(); applyView(); }
    if (e.key === "Escape") {
      if (S.tool === "measure" && S.measure && S.measure.a) { S.measure = null; drawMeasure(); return; }
      S.sel = null; drawSelection(); setTool("select");
    }
    if ((e.key === "Delete" || e.key === "Backspace") && S.sel) { const o = findSel(S.sel); if (o) { const s = S.sel; S.sel = null; edit(s.kind === "slab" ? { op: "delete", key: `slab:${o.id}`, bays: o.bays } : s.kind === "opening" ? { op: "opening", bay: o.bay, kind: null } : { op: "delete", key: o.key }); } }
    const n = parseInt(e.key, 10);
    if (n >= 1 && n <= (S.snap ? S.snap.levels.length : 0)) { S.level = n - 1; S.sel = null; renderGA(false); }
  });
}

async function undoRedo(which) {
  if (!S.snap || S.job) return;
  try {
    setSnap(await api("POST", `/api/${which}`));
    if (S.step === "ga") { drawGA(); drawScreen(); renderRail(); renderSide(); updateEmpty(); }
    if (S.step === "model" && window.reload3D) window.reload3D();
  }
  catch (e) { toast(e.message, true); }
}

window.addEventListener("hashchange", () => {
  const want = location.hash.slice(1);
  const b = $(`#steps [data-step="${want}"]`);
  if (b && !b.disabled && want !== S.step) setStep(want);
});

(async function boot() {
  bind();
  setTool("select");
  setTab("assistant");
  try {
    await refreshStatus();
    if (S.status.open) {
      setSnap(await api("GET", "/api/project"));
      const want = location.hash.slice(1);
      const ok = { home: true, plans: true, ga: S.snap.levels.length > 0, model: S.snap.has_ga, design: S.snap.has_ga, details: S.snap.has_ga, export: S.snap.has_ga };
      setStep(ok[want] ? want : S.snap.has_ga ? "ga" : "plans");
      if (!S.snap.design_code) await askDesignCode();
      if (S.snap.ga_detected) askExistingGA();
    }
    else setStep("home");
  } catch (e) { toast("Oracle Studio's server is not responding: " + e.message, true); setStep("home"); }
})();

/* Dark mode: the moon / sun button in the top bar. The choice is kept in this browser; until one is made, Studio
   follows the system's setting (the head of index.html applies it before the page paints). */
(function themeToggle() {
  const btn = document.getElementById("themeBtn");
  if (!btn) return;
  const show = () => {
    const dark = document.documentElement.dataset.theme === "dark";
    btn.title = dark ? "Light mode" : "Dark mode";
    btn.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
    btn.setAttribute("aria-pressed", String(dark));
  };
  btn.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("oracle-theme", next); } catch (e) { /* private window: this session only */ }
    show();
  });
  show();
})();
