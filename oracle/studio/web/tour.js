"use strict";
/* Oracle Studio: the "How to use" tour. Opens by itself the first time, and from the ? button (or the ? key)
   any time after. Each step has a small looping SVG animation; nothing here talks to the server. */

(function () {
  const SEEN_KEY = "oracleStudio.tourSeen.v2";
  const grid = (x0, y0, xs, ys) =>
    xs.map((x, k) => `<line class="t-grid t-draw" style="--d:${k * 0.08}s" x1="${x}" y1="${y0 - 14}" x2="${x}" y2="${ys[ys.length - 1] + 14}"/>`).join("") +
    ys.map((y, k) => `<line class="t-grid t-draw" style="--d:${0.3 + k * 0.08}s" x1="${x0 - 14}" y1="${y}" x2="${xs[xs.length - 1] + 14}" y2="${y}"/>`).join("");
  const col = (x, y, d, cls = "") => `<rect class="t-col t-pop ${cls}" style="--d:${d}s" x="${x - 5}" y="${y - 5}" width="10" height="10"/>`;
  const walls = `<rect class="t-wall" x="70" y="40" width="180" height="120" rx="2"/><line class="t-wall" x1="160" y1="40" x2="160" y2="160"/>
    <line class="t-wall" x1="70" y1="100" x2="160" y2="100"/><text class="t-room" x="115" y="75">Bedroom</text><text class="t-room" x="205" y="104">Hall</text>`;
  const XS = [70, 160, 250], YS = [40, 100, 160];

  const STEPS = [
    {
      title: "Welcome to Oracle Studio",
      body: `<p>Studio turns an architect's plans into a structural <b>General Arrangement</b>: the grid, columns, beams and slab panels for every floor.</p>
        <ul><li><b>Oracle</b> reads the drawing and its grid.</li><li><b>Claude</b> lays out the structure, the way an engineer would sketch it.</li>
        <li><b>You</b> check it, adjust it, and export a GA drawing.</li></ul>`,
      art: `${walls}${grid(70, 40, XS, YS)}
        ${XS.map((x, i) => YS.map((y, j) => col(x, y, 1.2 + (i + j) * 0.12)).join("")).join("")}
        <line class="t-beam t-draw" style="--d:2s" x1="70" y1="40" x2="250" y2="40"/><line class="t-beam t-draw" style="--d:2.1s" x1="70" y1="160" x2="250" y2="160"/>
        <line class="t-beam t-draw" style="--d:2.2s" x1="160" y1="40" x2="160" y2="160"/>`,
    },
    {
      title: "1 · Open a drawing",
      body: `<p>On the <b>Drawing</b> step, drop a <b>.dwg</b> or <b>.dxf</b> onto the page, or pick one from <b>Recent drawings</b>.</p>
        <p>Drawings you have already worked on say <span class="t-pill">GA in progress</span>. Click <b>Continue</b> to pick up where you stopped. Everything is saved automatically.</p>`,
      art: `<rect class="t-drop" x="70" y="80" width="180" height="90" rx="10"/>
        <text class="t-caption" x="160" y="150" text-anchor="middle">Drop a .dwg or .dxf here</text>
        <g class="t-file"><rect x="140" y="20" width="40" height="50" rx="4"/><path d="M168 20v12h12"/><text x="160" y="58" text-anchor="middle">DWG</text></g>
        <path class="t-tick t-draw" style="--d:1.6s" d="M147 115l9 9 18-20"/>`,
    },
    {
      title: "2 · Choose the floors",
      body: `<p>Studio finds the plans on the sheet and ticks the main floor plans. It leaves out elevations, sections, blow-ups and furniture plans.</p>
        <p>Each ticked floor gets its own <b>framing level</b>: its columns rise through that floor, and its beams and slab carry the floor above. The ground floor plan therefore carries the <b>first floor framing</b>.</p>`,
      art: `<rect class="t-view" x="25" y="30" width="80" height="40"/><text class="t-caption" x="65" y="85" text-anchor="middle">Elevation</text>
        <rect class="t-view" x="120" y="30" width="80" height="40"/><text class="t-caption" x="160" y="85" text-anchor="middle">Section</text>
        <rect class="t-view t-pick" style="--d:.6s" x="40" y="105" width="110" height="70"/><text class="t-caption t-pickt" style="--d:.6s" x="95" y="192" text-anchor="middle">Ground floor ✓</text>
        <rect class="t-view t-pick" style="--d:1.3s" x="170" y="105" width="110" height="70"/><text class="t-caption t-pickt" style="--d:1.3s" x="225" y="192" text-anchor="middle">First floor ✓</text>
        <rect class="t-view" x="215" y="30" width="80" height="40"/><text class="t-caption" x="255" y="85" text-anchor="middle">Roof plan</text>`,
    },
    {
      title: "3 · Let Claude lay out the GA",
      body: `<p>Press <b>Generate the GA</b>. You can tell Claude something first, such as <i>“keep spans under 6 m”</i>.</p>
        <p>It takes a few minutes, and you can watch <b>Claude's notes</b> as it works. Every column and beam is placed on a real grid intersection, and Oracle then sizes everything and checks it.</p>`,
      art: `${walls}${grid(70, 40, XS, YS)}
        <g class="t-spark"><path d="M292 18l3.5 9.5 9.5 3.5-9.5 3.5-3.5 9.5-3.5-9.5-9.5-3.5 9.5-3.5z"/></g>
        ${col(70, 40, 0.8)}${col(250, 40, 1.0)}${col(70, 160, 1.2)}${col(250, 160, 1.4)}${col(160, 40, 1.6)}${col(160, 160, 1.8)}${col(160, 100, 2.0)}
        <line class="t-beam t-draw" style="--d:2.2s" x1="70" y1="40" x2="250" y2="40"/><line class="t-beam t-draw" style="--d:2.35s" x1="70" y1="160" x2="250" y2="160"/>
        <line class="t-beam t-draw" style="--d:2.5s" x1="160" y1="40" x2="160" y2="160"/><line class="t-beam t-draw" style="--d:2.65s" x1="70" y1="40" x2="70" y2="160"/>
        <line class="t-beam t-draw" style="--d:2.8s" x1="250" y1="40" x2="250" y2="160"/>`,
    },
    {
      title: "4 · Adjust it yourself",
      body: `<p>Use the toolbar above the drawing (or the keys):</p>
        <div class="t-keys"><span><kbd>C</kbd> Column: click a grid intersection</span><span><kbd>B</kbd> Beam: click a grid segment, or drag along a line</span>
        <span><kbd>S</kbd> Slab: click a bay, or drag across several</span><span><kbd>G</kbd> Grid: add a grid line of your own</span><span><kbd>E</kbd> Erase</span><span><kbd>V</kbd> Select: see why an element is there, and change its size</span>
        <span><kbd>Ctrl</kbd>+<kbd>Z</kbd> Undo, anything</span></div>`,
      art: `${grid(70, 40, XS, YS)}${col(70, 40, 0, "t-still")}${col(250, 40, 0, "t-still")}${col(70, 160, 0, "t-still")}${col(250, 160, 0, "t-still")}
        <line class="t-beam t-still" x1="70" y1="40" x2="250" y2="40"/><line class="t-beam t-still" x1="70" y1="160" x2="250" y2="160"/>
        <circle class="t-ring" cx="160" cy="100" r="6"/>${col(160, 100, 1.6)}
        <line class="t-beam t-draw" style="--d:2.4s" x1="160" y1="100" x2="160" y2="40"/>
        <g class="t-cursor"><path d="M0 0l0 16 4.5-4 3 7 3-1.4-3-6.8 6 .2z"/></g>`,
    },
    {
      title: "5 · Or just ask Claude",
      body: `<p>In the <b>Assistant</b> tab, say what you want in plain words, for example:</p>
        <p class="t-quote">“Remove the column at N/6 and fix whatever that affects.”</p>
        <p>Claude makes the change (you can undo it) and explains what it did and why. You can also ask questions, such as <i>“why is there a column at D/3?”</i>.</p>`,
      art: `<g class="t-msg t-pop" style="--d:.2s"><rect x="120" y="18" width="180" height="34" rx="10" class="t-me"/><text x="210" y="40" text-anchor="middle" class="t-me-t">Remove the column at B/2</text></g>
        ${grid(40, 80, [40, 110, 180], [80, 150])}${col(40, 80, 0, "t-still")}${col(180, 80, 0, "t-still")}${col(40, 150, 0, "t-still")}${col(180, 150, 0, "t-still")}
        ${col(110, 80, 0, "t-fade")}<line class="t-beam t-still" x1="40" y1="80" x2="180" y2="80"/>
        <g class="t-msg t-pop" style="--d:2s"><rect x="200" y="95" width="110" height="56" rx="10" class="t-ai"/>
        <text x="210" y="115" class="t-ai-t">Done. The beam</text><text x="210" y="130" class="t-ai-t">now runs through</text><text x="210" y="145" class="t-ai-t">to the corners.</text></g>`,
    },
    {
      title: "6 · Check and measure",
      body: `<p><b>Checks</b> lists what needs attention: beams with nothing under them, long spans, columns standing in rooms, walls above with no beam. Click one to jump to it.</p>
        <p><kbd>M</kbd> <b>Measure</b> snaps to grid intersections, columns and wall corners. Grid dimensions run along the edges. Use <b>Show</b> on the left to hide the architecture, labels and so on.</p>`,
      art: `${walls}${grid(70, 40, XS, YS)}
        <path class="t-dim" d="M70 22H250M70 18v8M160 18v8M250 18v8"/><text class="t-dimt" x="115" y="17" text-anchor="middle">5000</text><text class="t-dimt" x="205" y="17" text-anchor="middle">5000</text>
        <circle class="t-pin" cx="230" cy="130" r="7"/><text class="t-pint" x="230" y="134" text-anchor="middle">!</text>
        <line class="t-measure t-draw" style="--d:.8s" x1="70" y1="100" x2="160" y2="100"/>
        <g class="t-pop" style="--d:1.8s"><rect x="80" y="108" width="72" height="22" rx="5" class="t-mlabel"/><text x="116" y="123" text-anchor="middle" class="t-mlabel-t">5,000 mm</text></g>`,
    },
    {
      title: "7 · Analyse and design",
      body: `<p>On the <b>Design</b> step, check the design basis (concrete, steel, covers, storey heights, loads), then press <b>Analyse in STAAD and design</b>.</p>
        <p>Oracle writes the STAAD.Pro model, STAAD analyses the whole frame in seconds, and Oracle designs every beam and column to <b>BS 8110</b>. Click any member to see its calculation clause by clause. Members that fail can be resized and re-run automatically.</p>`,
      art: `<rect class="t-view" x="40" y="60" width="240" height="0.1"/>
        <line class="t-beam t-still" x1="50" y1="70" x2="270" y2="70"/>
        ${col(50, 70, 0, "t-still")}${col(160, 70, 0, "t-still")}${col(270, 70, 0, "t-still")}
        ${[70, 95, 120, 145, 175, 200, 225, 250].map((x, k) => `<path class="t-load t-pop" style="--d:${0.1 + k * 0.05}s" d="M${x} 30v28m-4-6 4 6 4-6"/>`).join("")}
        <path class="t-bmd t-draw" style="--d:1s" d="M50 110 C 60 95, 75 90, 80 100 C 90 150, 130 150, 150 115 C 155 100, 165 100, 170 115 C 190 150, 230 150, 240 100 C 245 90, 260 95, 270 110"/>
        <g class="t-pop" style="--d:2.2s"><rect x="92" y="160" width="136" height="26" rx="6" class="t-mlabel"/><text x="160" y="178" text-anchor="middle" class="t-mlabel-t">3Y16 bottom · R8@175 ✓</text></g>`,
    },
    {
      title: "8 · Detail drawings",
      body: `<p>On the <b>Details</b> step, press <b>Make the detail drawings</b>. Oracle designs the footings, slabs and stairs, then details every member to <b>BS 8110</b>, <b>BS 8666</b> and the <b>Standard Method of Detailing</b>:</p>
        <ul><li>S-101 foundations, S-201 beams, S-301 columns, S-401 slabs, S-501 staircases;</li>
        <li>every bar labelled (<b>4Y16-03 T1</b>) and scheduled in a bar bending schedule.</li></ul>
        <p>Page through every sheet, then download the DXF drawings and schedules, one by one or all in a ZIP.</p>`,
      art: `<rect class="t-card t-pop" style="--d:.1s" x="30" y="40" width="260" height="120" rx="6"/>
        <line class="t-beam t-still" x1="50" y1="80" x2="270" y2="80"/>
        <line class="t-beam t-still" x1="50" y1="120" x2="270" y2="120"/>
        <path class="t-bmd t-draw" style="--d:.5s" d="M56 88h96M168 88h96"/>
        <path class="t-bmd t-draw" style="--d:1s" d="M60 104v8h200v-8"/>
        ${[70, 85, 100, 115, 130, 190, 205, 220, 235, 250].map((x, k) => `<line class="t-load t-pop" style="--d:${1.4 + k * 0.06}s" x1="${x}" y1="84" x2="${x}" y2="116"/>`).join("")}
        <g class="t-pop" style="--d:2.2s"><rect x="100" y="166" width="120" height="24" rx="6" class="t-mlabel"/><text x="160" y="182" text-anchor="middle" class="t-mlabel-t">3Y16-02 B1</text></g>`,
    },
    {
      title: "9 · Export",
      body: `<p>On the <b>Export</b> step, download:</p>
        <ul><li><b>DXF</b>: every framing level on standard S- layers, with dimensions, tags and a schedule, ready for AutoCAD.</li>
        <li><b>PNG</b> pictures of each level.</li><li>A <b>CSV</b> schedule for Excel.</li></ul>
        <p class="t-note">Sizes are the design's once the Design step has run.</p>`,
      art: `<g class="t-card t-pop" style="--d:.2s"><rect x="30" y="50" width="76" height="96" rx="8"/><text x="68" y="104" text-anchor="middle">DXF</text></g>
        <g class="t-card t-pop" style="--d:.6s"><rect x="122" y="50" width="76" height="96" rx="8"/><text x="160" y="104" text-anchor="middle">PNG</text></g>
        <g class="t-card t-pop" style="--d:1s"><rect x="214" y="50" width="76" height="96" rx="8"/><text x="252" y="104" text-anchor="middle">CSV</text></g>
        <path class="t-tick t-draw" style="--d:1.6s" d="M140 170l12 12 26-26"/>`,
    },
  ];

  let step = 0;
  const el = (id) => document.getElementById(id);

  function render() {
    const s = STEPS[step];
    el("tourArt").innerHTML = `<svg viewBox="0 0 320 200" aria-hidden="true">${s.art}</svg>`;
    el("tourTitle").textContent = s.title;
    el("tourBody").innerHTML = s.body;
    el("tourDots").innerHTML = STEPS.map((_, k) => `<button class="${k === step ? "on" : ""}" data-k="${k}" aria-label="Step ${k + 1}"></button>`).join("");
    el("tourDots").querySelectorAll("button").forEach((b) => b.onclick = () => { step = +b.dataset.k; render(); });
    el("tourBack").disabled = step === 0;
    el("tourNext").textContent = step === STEPS.length - 1 ? "Start using Studio" : "Next";
    el("tourCount").textContent = `${step + 1} of ${STEPS.length}`;
  }

  function open(at = 0) {
    step = at;
    el("tour").hidden = false;
    render();
    el("tourNext").focus();
  }

  function close() {
    el("tour").hidden = true;
    try { localStorage.setItem(SEEN_KEY, "1"); } catch { /* private window: it just shows again next time */ }
  }

  window.tourOpen = () => !el("tour").hidden;
  window.openTour = open;

  el("tourNext").onclick = () => { if (step === STEPS.length - 1) close(); else { step++; render(); } };
  el("tourBack").onclick = () => { if (step > 0) { step--; render(); } };
  el("tourClose").onclick = close;
  el("tourSkip").onclick = close;
  el("tour").addEventListener("click", (e) => { if (e.target.id === "tour") close(); });
  el("helpBtn").onclick = () => open(0);
  window.addEventListener("keydown", (e) => {
    if (!window.tourOpen()) {
      if (!document.getElementById("gaChoice").hidden) return;
      if (e.key === "?" && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) { e.preventDefault(); open(0); }
      return;
    }
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "ArrowRight") el("tourNext").click();
    else if (e.key === "ArrowLeft") el("tourBack").click();
  }, true);

  let seen = false;
  try { seen = localStorage.getItem(SEEN_KEY) === "1"; } catch { seen = false; }
  if (!seen) setTimeout(() => { if (document.getElementById("gaChoice").hidden) open(0); }, 500);
})();
