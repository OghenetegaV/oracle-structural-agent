"use strict";
/* Oracle Studio: the Design step. STAAD.Pro analyses the frame; Oracle designs every beam and column to
   BS 8110 from the results. Uses the helpers in app.js (api, runJob, toast, esc, S, setSnap). */

const D = { state: null, level: 0, tab: "beams", sel: null, saveTimer: null, running: false };

const BASIS_FIELDS = [
  ["Materials", [["fcu", "Concrete fcu", "N/mm²"], ["fy", "Main bars fy", "N/mm²"], ["fyv", "Links fyv", "N/mm²"]]],
  ["Cover to links", [["cover_slab", "Slabs", "mm"], ["cover_beam", "Beams", "mm"], ["cover_column", "Columns", "mm"], ["cover_foundation", "Foundations", "mm"]]],
  ["Heights", [["storey_height", "Floor to floor", "m"], ["foundation_depth", "Foundation below ground floor", "m"]]],
  ["Loads", [["finishes", "Floor finishes", "kN/m²"], ["partitions", "Light partitions", "kN/m²"], ["imposed", "Imposed (floors)", "kN/m²"],
    ["roof_dead", "Roof dead", "kN/m²"], ["roof_imposed", "Roof imposed", "kN/m²"], ["wall_load", "Walls (225 block, per m² face)", "kN/m²"],
    ["concrete_density", "Concrete density", "kN/m³"]]],
  ["Soil", [["bearing", "Allowable bearing pressure", "kN/m²"]]],
];

async function renderDesign() {
  const main = $("#screen-design .design-main");
  if (!D.state) {
    main.innerHTML = `<div class="design-head"><div><h1>Analysis and design</h1></div></div>
      <ol class="checklist">${checkItem("now", "Reading the design basis and the last results", "")}</ol>`;
  }
  try { D.state = await api("GET", "/api/design"); }
  catch (e) {
    const old = /not found/i.test(e.message);
    main.innerHTML = `<div class="design-head"><div><h1>Analysis and design</h1></div></div>
      <div class="card d-error"><h2>${old ? "This Studio needs restarting" : "The design step could not load"}</h2>
      <p>${old ? "It was started before the Design step was added, so its server does not know about it yet. Use <b>Restart Studio</b> in the orange bar at the top, or close the black Oracle Studio window and double-click <b>Launch Oracle.bat</b>."
        : esc(e.message)}</p>
      <button class="btn" id="dRetry">Try again</button></div>`;
    $("#dRetry").onclick = renderDesign;
    return;
  }
  drawBasis();
  drawDesignMain();
}

const RUN_STEPS = [
  ["Building", "Write the STAAD.Pro model from the GA"],
  ["STAAD.Pro is analysing", "STAAD.Pro analyses the frame"],
  ["Reading", "Read STAAD's forces and reactions"],
  ["Designing", "Design every beam and column to BS 8110"],
  ["Updating the GA", "Put the sizes the design needs into the GA"],
];

function checkItem(state, text, detail) {
  return `<li class="${state}"><span class="dot"></span><span>${esc(text)}</span><span class="d">${esc(detail || "")}</span></li>`;
}

/* The run as a checklist: what is done, what is happening now (with STAAD's timer), what comes next. */
function runChecklist(j, resize) {
  const round = (j.stage.match(/\(round (\d+)\)/) || [])[1];
  const stage = j.stage.replace(/ \(round \d+\)/, "");
  const at = RUN_STEPS.findIndex(([key]) => stage.startsWith(key));
  let h = RUN_STEPS.map(([, text], k) => checkItem(k < at ? "done" : k === at ? "now" : "", text,
    k === at ? (j.detail || "") : "")).join("");
  const r = +(round || 1);
  if (r > 1) h += checkItem("now", `Sizes changed, so analysing again (round ${r} of up to 6)`, "");
  return `<div class="card d-progress" style="display:block"><b>Working… ${fmtTime(j.elapsed)}</b>
    <span class="muted small"> · the whole run usually takes under a minute</span><ol class="checklist">${h}</ol></div>`;
}

function drawBasis() {
  const b = D.state.basis;
  const levels = (S.snap && S.snap.levels) || [];
  let h = `<h2>Design basis</h2><p class="muted small">BS 8110-1:1997. Changes are saved as you type and used on the next run.</p>`;
  for (const [group, fields] of BASIS_FIELDS) {
    h += `<div class="basis-group"><h3>${group}</h3>`;
    for (const [k, label, unit] of fields) {
      h += `<label class="basis-row"><span>${label}</span><input type="number" step="any" min="0" data-k="${k}" value="${b[k]}"><em>${unit}</em></label>`;
    }
    if (group === "Heights" && levels.length > 1) {
      h += `<div class="small muted" style="margin:6px 0 4px">Each storey (blank = floor to floor above):</div>`;
      levels.forEach((l, k) => {
        const v = (b.storey_heights || [])[k] || "";
        h += `<label class="basis-row"><span>${esc(l.over.replace(/ PLAN$/i, "").toLowerCase())}</span><input type="number" step="any" min="0" data-storey="${k}" value="${v}" placeholder="${b.storey_height}"><em>m</em></label>`;
      });
    }
    h += `</div>`;
  }
  $("#basisForm").innerHTML = h;
  $$("#basisForm input").forEach((inp) => inp.oninput = () => {
    clearTimeout(D.saveTimer);
    D.saveTimer = setTimeout(saveBasis, 600);
  });
}

async function saveBasis() {
  const body = {};
  $$("#basisForm input[data-k]").forEach((i) => { if (i.value !== "") body[i.dataset.k] = parseFloat(i.value); });
  const heights = [];
  $$("#basisForm input[data-storey]").forEach((i) => { heights[+i.dataset.storey] = i.value === "" ? 0 : parseFloat(i.value); });
  body.storey_heights = heights;
  try { const r = await api("PUT", "/api/design/basis", body); D.state.basis = r.basis; $("#basisSaved").textContent = "Saved"; }
  catch (e) { toast(e.message, true); }
}

function statusChip(ok, ratio) {
  return ok ? `<span class="count ok" title="Demand / capacity ${ratio}">✓ ${Math.round(ratio * 100)}%</span>`
    : `<span class="count err">✗ fails</span>`;
}

function drawDesignMain(progress) {
  const st = D.state, r = st.results, staad = st.staad;
  const el = $("#screen-design .design-main");
  const engine = staad.engine ? `<span class="count ok">STAAD.Pro found</span>` : `<span class="count err">STAAD.Pro not found</span>`;
  let h = `<div class="design-head">
      <div><h1>Analysis and design</h1>
        <p class="muted">STAAD.Pro analyses the whole frame; Oracle designs every beam and column to BS 8110 from its results. ${engine}</p></div>
      <div class="design-actions">
        <span class="small muted">After every design the GA takes the sizes it needs (standard sections), and Oracle analyses again until nothing changes.</span>
        <div class="row-btns">
          <button class="btn primary" id="dRun" ${staad.engine && !D.running ? "" : "disabled"}>${r ? "Re-run analysis and design" : "Analyse in STAAD and design"}</button>
          <button class="btn" id="dOpen" ${staad.gui ? "" : "disabled"} title="Opens the model in the STAAD.Pro program, to inspect it there">Open in STAAD.Pro</button>
          <a class="btn" href="/api/design/std" title="Download the STAAD input file">Download .std</a>
        </div></div></div>`;
  if (progress) h += runChecklist(progress, D.resize);
  if (!r) {
    h += `<div class="card d-empty"><h2>Not analysed yet</h2><p class="muted">Check the design basis on the left, then press <b>Analyse in STAAD and design</b>. Oracle writes the STAAD model from the GA (columns fixed at foundation level, slab loads to the beams by BS 8110 Table 3.15, walls above on the beams under them, the roof), runs STAAD's engine, and designs every member. It takes seconds.</p></div>`;
    el.innerHTML = h;
    bindDesignButtons();
    return;
  }
  const c = r.counts;
  h += `<div class="d-cards">
      <div class="card d-card"><div class="k">STAAD model</div><div class="v">${r.model.members}</div><div class="s">members, ${r.model.joints} joints, ${r.model.supports} supports</div></div>
      <div class="card d-card"><div class="k">Total load at foundations</div><div class="v">${r.totals.uls.toLocaleString("en-GB")} kN</div><div class="s">ultimate; dead ${r.totals.dead.toLocaleString("en-GB")}, imposed ${r.totals.imposed.toLocaleString("en-GB")} kN</div></div>
      <div class="card d-card ${c.failed ? "bad" : "good"}"><div class="k">Design</div><div class="v">${c.failed ? `${c.failed} fail` : "All pass"}</div><div class="s">${c.beams} beams, ${c.columns} columns${r.rounds > 1 ? `, after ${r.rounds} rounds` : ""}</div></div>
    </div>`;
  if (r.ga_changes && r.ga_changes.length) h += `<div class="card d-notes" style="padding:10px 14px"><b>The GA was updated with ${r.ga_changes.length} size${r.ga_changes.length === 1 ? "" : "s"}:</b> ${esc(r.ga_changes.slice(0, 30).join("; "))}${r.ga_changes.length > 30 ? "…" : ""}. Undo takes them back.</div>`;
  const questions = r.levels.flatMap((l, k) => l.beams.filter((x) => x.question).map((x) => ({ ...x, level: k })));
  if (questions.length) h += `<div class="card d-ask"><h3>Your decision is needed (${questions.length})</h3>
      <p class="muted small">No standard section works for ${questions.length === 1 ? "this beam" : "these beams"}, so Oracle will not choose on its own.</p>
      ${questions.map((x) => `<div class="ask-item"><p>${esc(x.question.text)}</p><div class="row-btns" style="justify-content:flex-start">
        ${x.question.options.map((o) => `<button class="btn small ${o.id === "allow150" ? "primary" : ""}" data-decide="${esc(x.key)}" data-choice="${o.id}" data-sec="${o.section ? o.section.join(",") : ""}" data-level="${x.level}" data-id="${esc(x.id)}">${esc(o.label)}</button>`).join("")}
      </div></div>`).join("")}</div>`;
  if (c.failed) h += `<div class="card d-warn"><b>${c.failed} member${c.failed === 1 ? "" : "s"} fail.</b> Each has a suggested size. <button class="btn small" id="dApply">Use the suggested sizes</button> then re-run. (These are members with no standard section that works; see their calculations.)</div>`;
  h += `<div class="d-tabs">${r.levels.map((l, k) => `<button class="${k === D.level ? "active" : ""}" data-lv="${k}">${esc(l.name)}</button>`).join("")}
    <span class="sep"></span>${["beams", "columns"].map((t) => `<button class="${t === D.tab ? "active" : ""}" data-tab="${t}">${t === "beams" ? "Beams" : "Columns"}</button>`).join("")}
    <span class="muted small" style="margin-left:auto">Ran ${new Date(r.ran).toLocaleString("en-GB")}</span></div>`;
  const L = r.levels[D.level] || r.levels[0];
  if (D.tab === "beams") {
    h += `<div class="d-table-wrap"><table class="sched d-table"><thead><tr><th>Mark</th><th>Span</th><th>Size</th><th>M support / span / support (kNm)</th><th>V (kN)</th><th>Top (start)</th><th>Bottom</th><th>Top (end)</th><th>Links</th><th>Status</th></tr></thead><tbody>
      ${L.beams.map((b) => `<tr data-id="${b.id}" class="${D.sel === b.id ? "sel" : ""}${b.ok ? "" : " bad"}"><td><b>${b.id}</b><div class="muted small">${esc(b.from)}–${esc(b.to)}</div></td>
        <td>${(b.span / 1000).toFixed(2)} m</td><td>${b.section.join("×")}</td>
        <td>${b.forces.m_start} / ${b.forces.m_span} / ${b.forces.m_end}</td><td>${b.forces.v}</td>
        <td>${b.top_start ? b.top_start.text : "—"}</td><td>${b.bottom ? b.bottom.text : "—"}</td><td>${b.top_end ? b.top_end.text : "—"}</td>
        <td>${b.links ? `R${b.links.dia}@${b.links.spacing}` : "—"}</td><td>${statusChip(b.ok, b.ratio)}</td></tr>`).join("")}</tbody></table></div>`;
  } else {
    h += `<div class="d-table-wrap"><table class="sched d-table"><thead><tr><th>Mark</th><th>Grid</th><th>Size</th><th>N (kN)</th><th>Mx / My (kNm)</th><th>Bars</th><th>Links</th><th>Status</th></tr></thead><tbody>
      ${L.columns.map((c2) => `<tr data-id="${c2.id}" class="${D.sel === c2.id ? "sel" : ""}${c2.ok ? "" : " bad"}"><td><b>${c2.id}</b></td><td>${esc(c2.ref)}</td>
        <td>${c2.section.join("×")}${c2.slender ? ' <span class="muted small">slender</span>' : ""}</td><td>${c2.forces.N}</td><td>${c2.forces.Mx} / ${c2.forces.My}</td>
        <td>${c2.bars ? c2.bars.text : "—"}</td><td>${c2.links ? `R${c2.links.dia}@${c2.links.spacing}` : "—"}</td><td>${statusChip(c2.ok, c2.ratio)}</td></tr>`).join("")}</tbody></table></div>`;
  }
  if (r.notes && r.notes.length) h += `<details class="d-notes"><summary>Model notes (${r.notes.length})</summary><ul>${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></details>`;
  el.innerHTML = h;
  bindDesignButtons();
  $$(".d-tabs [data-lv]", el).forEach((b) => b.onclick = () => { D.level = +b.dataset.lv; D.sel = null; drawDesignMain(); drawCalc(); });
  $$(".d-tabs [data-tab]", el).forEach((b) => b.onclick = () => { D.tab = b.dataset.tab; D.sel = null; drawDesignMain(); drawCalc(); });
  $$(".d-table tbody tr", el).forEach((tr) => tr.onclick = () => { D.sel = tr.dataset.id; drawDesignMain(); drawCalc(); });
  drawCalc();
}

function drawCalc() {
  const box = $("#calcPanel"), r = D.state && D.state.results;
  if (!r || !D.sel) {
    box.innerHTML = `<div class="empty-d muted">Click a beam or column to see its design calculation, clause by clause.</div>`;
    return;
  }
  const L = r.levels[D.level];
  const item = (D.tab === "beams" ? L.beams : L.columns).find((x) => x.id === D.sel);
  if (!item) { box.innerHTML = ""; return; }
  const title = D.tab === "beams" ? `Beam ${item.id} · ${item.from}–${item.to}` : `Column ${item.id} · ${item.ref}`;
  let h = `<div class="kind">${D.tab === "beams" ? "Beam" : "Column"} design · BS 8110</div><h2>${esc(title)}</h2>`;
  if (D.tab === "beams" && item.diagram && item.diagram.length > 2) h += momentDiagram(item);
  h += `<ol class="calc">${item.calc.map((l) => `<li class="${l.startsWith("    ") ? "provide" : ""}">${esc(l.trim())}</li>`).join("")}</ol>`;
  if (item.problems.length) h += item.problems.map((p) => `<div class="issue error"><span class="ic">!</span><div class="m">${esc(p)}</div></div>`).join("");
  if (item.suggest) h += `<p>Suggested size: <b>${item.suggest.join(" × ")}</b> mm. <button class="btn small" id="useSuggest">Use it</button></p>`;
  box.innerHTML = h;
  if ($("#useSuggest")) $("#useSuggest").onclick = async () => {
    const lv = S.snap.levels.find((l) => l.plan_id === L.plan_id) ? L.plan_id : null;
    try { setSnap(await api("POST", "/api/ga/edit", { level: lv, op: "size", key: item.key, section: item.suggest })); toast("Size changed in the GA. Re-run to check it."); }
    catch (e) { toast(e.message, true); }
  };
}

function momentDiagram(b) {
  const pts = b.diagram, W = 320, H = 120, pad = 14;
  const env = b.envelope && b.envelope.length ? b.envelope : null;
  const L = pts[pts.length - 1][0] || 1;
  const mmax = Math.max(1, ...pts.map((p) => Math.abs(p[1])), ...(env ? env.flatMap((e) => [Math.abs(e[1]), Math.abs(e[2])]) : []));
  const x = (v) => pad + (v / L) * (W - 2 * pad), y = (m) => H / 2 + (m / mmax) * (H / 2 - pad);   // sagging drawn below the line
  const path = pts.map((p, k) => `${k ? "L" : "M"}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join("");
  const fill = `M${x(0)} ${H / 2}` + pts.map((p) => `L${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join("") + `L${x(L)} ${H / 2}Z`;
  return `<svg class="bmd" viewBox="0 0 ${W} ${H}"><path d="${fill}" class="bmd-fill"/><line x1="${pad}" y1="${H / 2}" x2="${W - pad}" y2="${H / 2}" class="bmd-axis"/>
    ${env ? `<path d="${env.map((e, k) => `${k ? "L" : "M"}${x(e[0]).toFixed(1)} ${y(e[1]).toFixed(1)}`).join("")}" class="bmd-env"/><path d="${env.map((e, k) => `${k ? "L" : "M"}${x(e[0]).toFixed(1)} ${y(e[2]).toFixed(1)}`).join("")}" class="bmd-env"/>` : ""}
    <path d="${path}" class="bmd-line"/><text x="${pad}" y="11" class="bmd-t">Bending moment (ultimate), max ${mmax.toFixed(0)} kNm · sagging below${env ? " · dashed: envelope of the load patterns" : ""}</text></svg>
    ${b.governs ? `<div class="small muted" style="margin:-4px 0 8px">Governing arrangement: support ${esc(b.from)} ${arr(b.governs.m_start)}, span ${arr(b.governs.m_span)}, support ${esc(b.to)} ${arr(b.governs.m_end)}.</div>` : ""}`;
}

function arr(c) {
  if (c === 100 || c === 3) return "all bays loaded";
  const names = (D.state && D.state.results && D.state.results.model && D.state.results.model.patterns) || [];
  return `pattern ${c - 100}${names[c - 101] ? ` (${names[c - 101]})` : ""}`;
}

function bindDesignButtons() {
  $$("[data-decide]").forEach((btn) => btn.onclick = async () => {
    const body = { key: btn.dataset.decide, choice: btn.dataset.choice };
    if (btn.dataset.sec) body.section = btn.dataset.sec.split(",").map(Number);
    try {
      const r = await api("POST", "/api/design/decide", body);
      setSnap(r);
      if (body.choice === "ga") { S.level = +btn.dataset.level; setStep("ga"); select({ kind: "beam", id: btn.dataset.id, key: body.key, level: S.level }, true); return; }
      toast(body.choice === "allow150" ? `Allowed. ${btn.dataset.id} is now ${body.section.join(" × ")}; re-run the design to check it.` : `${btn.dataset.id} left as it is; it will not be asked about again.`);
      btn.closest(".ask-item").remove();
    } catch (e) { toast(e.message, true); }
  });
  if ($("#dRun")) $("#dRun").onclick = runDesign;
  if ($("#dOpen")) $("#dOpen").onclick = async () => {
    try { await api("POST", "/api/design/open"); toast("Opening the model in STAAD.Pro…"); } catch (e) { toast(e.message, true); }
  };
  if ($("#dApply")) $("#dApply").onclick = async () => {
    try { const r = await api("POST", "/api/design/apply"); setSnap(r); toast(`${r.resized} member sizes changed in the GA. Re-run to check them.`); }
    catch (e) { toast(e.message, true); }
  };
}

async function runDesign() {
  if (D.running) return;
  D.running = true;
  const resize = true;
  drawDesignMain({ stage: "Building", detail: "", elapsed: 0 });
  try {
    const out = await runJob(api("POST", "/api/design/run", { resize }), { overlay: false, onProgress: (j) => drawDesignMain(j) });
    setSnap(out);
    D.state.results = out.design;
    D.sel = null;
    const c = out.design.counts;
    toast(c.failed ? `${c.failed} members still fail. See the red rows.` : "Every beam and column passes.");
  } catch (e) { toast(e.message, true); }
  finally { D.running = false; drawDesignMain(); }
}

window.renderDesign = renderDesign;
