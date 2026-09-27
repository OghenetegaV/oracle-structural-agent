"use strict";
/* Oracle Studio: the Details step. Makes the five detail drawings (foundations, columns, beams, slabs,
   staircases) from the GA and its BS 8110 design, previews every sheet, and offers the DXF drawings and bar
   bending schedules. Uses the helpers in app.js (api, runJob, toast, esc, $, $$) and checkItem / fmtTime from
   design.js. */

const DT = { state: null, key: null, sheet: 1, running: false, progress: null };

const DT_ABOUT = {
  foundations: "Pad footings designed from STAAD's reactions and the soil's bearing pressure, grouped into types: layout, type details and schedule.",
  columns: "Column types from footing to roof: elevations with kickers, laps and link zones, and a section of every storey.",
  beams: "Every continuous beam in elevation with its support bars, hangers, bottom bars and link zones, and its sections. Identical beams are drawn once.",
  slabs: "Every slab panel designed to BS 8110 Tables 3.12 and 3.14: bottom and top reinforcement plans, typical details and a panel schedule.",
  stairs: "Dog-leg stairs laid out in each stair zone and designed to BS 8110 section 3.10: plan and a section through each flight.",
};

async function renderDrawings() {
  const el = $("#screen-details .drawings");
  if (!DT.state) el.innerHTML = `<div class="drawings-main"><h1>Detail drawings</h1><ol class="checklist">${checkItem("now", "Reading the last drawings", "")}</ol></div>`;
  try { DT.state = await api("GET", "/api/details"); DT.info = await api("GET", "/api/project/info"); }
  catch (e) {
    const old = /not found/i.test(e.message);
    el.innerHTML = `<div class="drawings-main"><h1>Detail drawings</h1><div class="card d-error"><h2>${old ? "This Studio needs restarting" : "The Details step could not load"}</h2>
      <p>${old ? "It was started before the Details step was added. Use <b>Restart Studio</b> in the orange bar at the top, or close the black Oracle Studio window and double-click <b>Launch Oracle.bat</b>." : esc(e.message)}</p>
      <button class="btn" id="dtRetry">Try again</button></div></div>`;
    $("#dtRetry").onclick = renderDrawings;
    return;
  }
  const m = DT.state.manifest;
  if (m && !m.drawings.some((d) => d.key === DT.key)) { DT.key = m.drawings[0].key; DT.sheet = 1; }
  drawDrawings();
}

/* The title block of every sheet: what the engineer fills in here. Logos and the project code stay empty. */
const TB_FIELDS = [["title", "Project title", "text"], ["location", "Location", "text"],
  ["drawn_by", "Drawn by", "text"], ["drawn_date", "Date", "date"], ["checked_by", "Checked by", "text"], ["checked_date", "Date", "date"],
  ["approved_by", "Approved by", "text"], ["approved_date", "Date", "date"]];
const toIso = (v) => { const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(v || ""); return m ? `${m[3]}-${m[2]}-${m[1]}` : ""; };
const fromIso = (v) => { const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v || ""); return m ? `${m[3]}/${m[2]}/${m[1]}` : ""; };

function titleBlockCard() {
  const info = (DT.info && DT.info.info) || {};
  const open = DT.tbOpen ?? !info.title;
  const field = ([k, label, type]) => `<label class="tb-f ${type === "date" ? "tb-date" : ""}"><span>${label}</span>
    <input data-tb="${k}" type="${type}" value="${esc(type === "date" ? toIso(info[k]) : info[k] || "")}" ${k === "title" ? `placeholder="${esc((DT.info && DT.info.default_title) || "")}"` : ""}></label>`;
  return `<details class="card tb-card" ${open ? "open" : ""}><summary><b>Title block</b>
      <span class="muted small">${info.title ? esc(info.title) + (info.location ? ", " + esc(info.location) : "") : "Project title, location, and who drew, checked and approved the drawings"}</span></summary>
    <div class="tb-grid">${field(TB_FIELDS[0])}${field(TB_FIELDS[1])}
      <div class="tb-row">${field(TB_FIELDS[2])}${field(TB_FIELDS[3])}</div>
      <div class="tb-row">${field(TB_FIELDS[4])}${field(TB_FIELDS[5])}</div>
      <div class="tb-row">${field(TB_FIELDS[6])}${field(TB_FIELDS[7])}</div></div>
    <p class="muted small" style="margin:8px 0 0">The company logo, client logo and project code boxes are left empty on every sheet for you to fill in. <span id="tbSaved"></span></p></details>`;
}

async function saveTitleBlock() {
  const body = {};
  $$("[data-tb]").forEach((i) => { body[i.dataset.tb] = i.type === "date" ? fromIso(i.value) : i.value; });
  try { DT.info = { ...DT.info, ...(await api("PUT", "/api/project/info", body)) }; $("#tbSaved").textContent = "Saved. Remake the drawings to use it."; }
  catch (e) { toast(e.message, true); }
}

function drawingsChecklist(j) {
  const stages = DT.state.stages;
  const at = stages.indexOf(j.stage);
  const items = stages.map((s, k) => checkItem(k < at ? "done" : k === at ? "now" : "", s, "")).join("");
  return `<div class="card d-progress" style="display:block"><b>Making the drawings… ${fmtTime(j.elapsed)}</b>
    <span class="muted small"> · usually under half a minute</span><ol class="checklist">${items}</ol></div>`;
}

function drawDrawings() {
  const el = $("#screen-details .drawings");
  const st = DT.state, m = st.manifest;
  const stale = st.stale;
  let h = `<div class="drawings-main"><div class="design-head">
      <div><h1>Detail drawings</h1>
        <p class="muted">Five drawings to BS 8110, BS 8666 and the Standard Method of Detailing, each with its bar bending schedule. Every bar is scheduled; every sheet has its notes and title block.</p></div>
      <div class="row-btns">
        <button class="btn primary" id="dtRun" ${stale || DT.running ? "disabled" : ""}>${m ? "Remake the drawings" : "Make the detail drawings"}</button>
        ${m ? `<a class="btn" href="/api/details/zip">Download all (ZIP)</a>` : ""}
      </div></div>`;
  h += titleBlockCard();
  if (stale) h += `<div class="card d-warn"><b>${esc(stale)}</b> <button class="btn small" onclick="setStep('design')">Go to Design</button></div>`;
  if (DT.progress) h += drawingsChecklist(DT.progress);
  if (!m) {
    h += `<div class="card d-empty"><h2>No drawings yet</h2><p class="muted">Oracle designs the footings, slabs and stairs, and details every member from the Design step's results:
      foundations (S-101), beams (S-201), columns (S-301), slabs (S-401) and staircases (S-501). Press <b>Make the detail drawings</b>.</p></div></div>`;
    el.innerHTML = h;
    bindDrawings();
    return;
  }
  if (!stale && st.design_ran && m.design_ran !== st.design_ran) {
    h += `<div class="card d-warn">The design has been re-run since these drawings were made. <b>Remake the drawings</b> to bring them up to date.</div>`;
  }
  h += `<div class="dt-cards">${m.drawings.map((d) => `
      <button class="card dt-card ${d.key === DT.key ? "active" : ""}" data-key="${d.key}">
        <div class="k">${d.number}</div><div class="t">${esc(d.title)}</div>
        <div class="s">${d.sheets} sheet${d.sheets === 1 ? "" : "s"} · ${d.bars} bar marks · ${(d.total_kg / 1000).toFixed(2)} t</div>
        ${d.notes.length ? `<div class="n">${d.notes.length} note${d.notes.length === 1 ? "" : "s"} for the engineer</div>` : ""}
      </button>`).join("")}
      <div class="card dt-card total"><div class="k">All drawings</div><div class="t">${(m.total_kg / 1000).toFixed(2)} t of steel</div>
        <div class="s">made ${new Date(m.made).toLocaleString("en-GB")}</div></div></div>`;
  const d = m.drawings.find((x) => x.key === DT.key) || m.drawings[0];
  const massRows = Object.entries(d.mass).map(([dia, kg]) => `<tr><td>${dia} mm</td><td>${kg.toLocaleString("en-GB")} kg</td></tr>`).join("");
  h += `<div class="dt-body">
      <div class="dt-viewer card">
        <div class="dt-bar">
          <b>${d.number} ${esc(d.title)}</b>
          <span class="dt-pager"><button class="btn small" id="dtPrev" ${DT.sheet <= 1 ? "disabled" : ""}>‹</button>
            <span>Sheet ${DT.sheet} of ${d.sheets}</span>
            <button class="btn small" id="dtNext" ${DT.sheet >= d.sheets ? "disabled" : ""}>›</button></span>
          <a class="btn small" id="dtOpen" target="_blank" href="/api/details/sheet/${d.key}/${DT.sheet}">Open full size</a>
        </div>
        <div class="dt-sheet" id="dtSheet"><div class="dt-loading"><div class="spinner"></div><span>Drawing sheet ${DT.sheet}… the first view of a sheet takes a few seconds</span></div>
          <img id="dtImg" alt="${esc(d.title)}, sheet ${DT.sheet}" hidden></div>
      </div>
      <aside class="dt-side">
        <div class="card dt-info"><h3>${esc(d.title)}</h3><p class="muted small">${DT_ABOUT[d.key] || ""}</p>
          <div class="row-btns"><a class="btn primary small" href="/api/details/file/${encodeURIComponent(d.dxf)}">Download DXF</a>
          <a class="btn small" href="/api/details/file/${encodeURIComponent(d.csv)}">Bar schedule (CSV)</a></div>
          <table class="sched dt-mass"><thead><tr><th>Bar size</th><th>Mass</th></tr></thead><tbody>${massRows}
            <tr class="tot"><td>Total</td><td>${d.total_kg.toLocaleString("en-GB")} kg</td></tr></tbody></table>
          ${drawingExtra(d)}</div>
        ${d.notes.length ? `<div class="card dt-notes"><h3>Notes for the engineer</h3><ul>${d.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></div>` : ""}
      </aside></div></div>`;
  el.innerHTML = h;
  bindDrawings();
  const img = $("#dtImg");
  img.onload = () => { img.hidden = false; const l = $("#dtSheet .dt-loading"); if (l) l.remove(); };
  img.onerror = () => { const l = $("#dtSheet .dt-loading"); if (l) l.innerHTML = "<span>This sheet could not be drawn. Download the DXF to see it.</span>"; };
  img.src = `/api/details/sheet/${d.key}/${DT.sheet}?t=${encodeURIComponent(m.made)}`;
}

function drawingExtra(d) {
  if (d.key === "columns" && d.types) {
    return `<h4>Column types</h4><table class="sched small"><tbody>${d.types.map((t) => `<tr><td><b>${t.type}</b></td><td>${t.refs.length} no.</td><td class="muted">${esc(t.refs.slice(0, 8).join(", "))}${t.refs.length > 8 ? "…" : ""}</td></tr>`).join("")}</tbody></table>`;
  }
  if (d.key === "slabs" && d.panels) {
    const thick = {};
    d.panels.forEach((p) => { thick[p.h] = (thick[p.h] || 0) + 1; });
    const fails = d.panels.filter((p) => !p.ok).length;
    return `<h4>Slab panels</h4><p class="small">${d.panels.length} panels: ${Object.entries(thick).map(([hh, n]) => `${n} at ${hh} mm`).join(", ")}${fails ? `; <b class="err-text">${fails} do not pass</b>` : ""}.</p>`;
  }
  if (d.key === "stairs" && d.stairs) {
    if (!d.stairs.length) return `<p class="small muted">No stair zones were found on the plans under a floor.</p>`;
    return `<h4>Stair types</h4><table class="sched small"><tbody>${d.stairs.map((s) => `<tr><td><b>${s.type}</b></td><td>${s.count} no.</td><td>waist ${s.waist || "–"}</td><td class="muted">${esc(s.at.join("; "))}</td></tr>`).join("")}</tbody></table>`;
  }
  return "";
}

function bindDrawings() {
  const tb = $(".tb-card");
  if (tb) tb.ontoggle = () => { DT.tbOpen = tb.open; };
  $$("[data-tb]").forEach((i) => i.oninput = () => { clearTimeout(DT.tbTimer); DT.tbTimer = setTimeout(saveTitleBlock, 600); });
  const run = $("#dtRun");
  if (run) run.onclick = makeDrawings;
  $$(".dt-card[data-key]").forEach((b) => b.onclick = () => { DT.key = b.dataset.key; DT.sheet = 1; drawDrawings(); });
  const prev = $("#dtPrev"), next = $("#dtNext");
  if (prev) prev.onclick = () => { DT.sheet -= 1; drawDrawings(); };
  if (next) next.onclick = () => { DT.sheet += 1; drawDrawings(); };
}

async function makeDrawings() {
  if (DT.running) return;
  DT.running = true;
  DT.progress = { stage: DT.state.stages[0], elapsed: 0 };
  drawDrawings();
  try {
    const r = await runJob(api("POST", "/api/details/run"), { overlay: false, onProgress: (j) => { DT.progress = j; drawDrawings(); } });
    DT.state.manifest = r.manifest;
    DT.key = DT.key || r.manifest.drawings[0].key;
    DT.sheet = 1;
    toast(`Made ${r.manifest.drawings.reduce((a, d) => a + d.sheets, 0)} sheets: ${(r.manifest.total_kg / 1000).toFixed(1)} t of steel.`);
  } catch (e) {
    toast(e.message, true);
  } finally {
    DT.running = false;
    DT.progress = null;
    await renderDrawings();
  }
}
