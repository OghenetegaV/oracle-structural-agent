"use strict";
/* Oracle Studio: full screen for the drawing views (the GA, the 3D model, the plans sheet, the detail drawings).
   The view fills the window; on phones the browser's own bars hide too where the browser allows it. × , Esc or the
   Back button returns. Uses $ and S from app.js. */

const FULL = { sel: null };
const FULL_ICON = `<svg viewBox="0 0 24 24"><path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/></svg>`;

function toggleFull(sel) { if (FULL.sel === sel) exitFull(); else enterFull(sel); }

function enterFull(sel) {
  if (FULL.sel) hideFull();
  const el = $(sel);
  if (!el) return;
  FULL.sel = sel;
  history.pushState({ full: true }, "");                    // the phone's Back button leaves full screen
  dressFull(el);
  const phone = matchMedia("(max-width: 900px)").matches;
  const root = document.documentElement;
  if (phone && root.requestFullscreen && !document.fullscreenElement) root.requestFullscreen().catch(() => { /* iOS: the CSS alone */ });
}

function dressFull(el) {
  el.classList.add("is-full");
  document.body.classList.add("has-full");
  if (!el.querySelector(":scope > .full-exit")) {
    const x = document.createElement("button");
    x.className = "full-exit"; x.type = "button"; x.title = "Exit full screen (Esc)"; x.setAttribute("aria-label", "Exit full screen");
    x.innerHTML = `<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg>`;
    x.onclick = exitFull;
    el.append(x);
  }
  if (FULL.sel === "#canvasWrap") fullLevel(el);
}

/* On the GA in full screen: which level is shown, and a tap to go to the next one. */
function fullLevel(el) {
  let b = el.querySelector(":scope > .full-level");
  const levels = (S.snap && S.snap.levels) || [];
  if (levels.length < 2) { if (b) b.remove(); return; }
  if (!b) {
    b = document.createElement("button");
    b.className = "full-level"; b.type = "button"; b.title = "Show the next level";
    b.onclick = () => { S.level = (S.level + 1) % levels.length; S.sel = null; renderGA(false); fullLevel(el); };
    el.append(b);
  }
  b.innerHTML = `${esc(levels[S.level].name)} <span>${S.level + 1} / ${levels.length} ›</span>`;
}

function hideFull() {
  if (!FULL.sel) return;
  const el = $(FULL.sel);
  if (el) {
    el.classList.remove("is-full");
    el.querySelectorAll(":scope > .full-exit, :scope > .full-level").forEach((x) => x.remove());
  }
  FULL.sel = null;
  document.body.classList.remove("has-full");
  if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => {});
}

function exitFull() {
  if (!FULL.sel) return;
  if (history.state && history.state.full) history.back();  // popstate hides it
  else hideFull();
}

window.addEventListener("popstate", hideFull);
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && FULL.sel) exitFull(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && FULL.sel) exitFull(); });
/* A view redrawn while in full screen (the detail drawings, on a new sheet) stays in full screen. */
window.fullAgain = () => { if (FULL.sel) { const el = $(FULL.sel); if (el) dressFull(el); } };
window.toggleFull = toggleFull;
window.hideFull = hideFull;
