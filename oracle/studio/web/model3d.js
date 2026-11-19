/* Oracle Studio: the 3D structural model (the "3D model" step).

   The whole structure from /api/model3d (oracle/studio/model3d.py) drawn as solids at their true sizes and levels:
   columns, beams and slabs of every framing level, the walls, the staircases and the foundations. Orbit, pan and
   zoom; click anything to see it and change it. Changes go through the same GA edits and design decisions as the
   2D screens, so the plans, the 3D model and the drawings always agree.

   Coordinates: the model is in plan millimetres (x right, y up the sheet) with z up from the ground floor; the
   scene is in metres with three.js's y up, so plan (x, y, z) is scene (x, z, −y). */

import * as THREE from "three";
import { OrbitControls } from "/web/vendor/three/OrbitControls.js";

const M = {
  data: null, scene: null, camera: null, renderer: null, controls: null, root: null, groups: {}, pick: [],
  sel: null, hover: null, tool: "select", workLevel: 0, upTo: -1, colour: "material", running: false, fitted: false,
  marker: null, ray: new THREE.Raycaster(), loading: false, down: null,
  show: { columns: true, beams: true, slabs: true, walls: true, stairs: true, foundation: true, groundslab: true, grid: true, ground: false, labels: false },
};
window.M3D = M;

const W = (x, y, z) => new THREE.Vector3(x / 1000, z / 1000, -y / 1000);    // plan mm -> scene m
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const dark = () => document.documentElement.dataset.theme === "dark";

const TONES = {
  column: 0x8d97a6, beam: 0xaeb7c4, slab: 0xd3d9e1, wall: 0xd9c7a3, stair: 0xc3cad4, landing: 0xc8ced7,
  pad: 0xa39a8b, strip: 0xb3a995, gbeam: 0x9b927f, raft: 0xa89f8f, cap: 0x9d9484, pile: 0x7f786c,
  groundslab: 0xcfd0c6, ground: 0x8a7a5c,
};
const RESULT = { ok: 0x2fa267, fail: 0xd64545, none: 0xb9bec7 };
const LEVEL_TONES = [0x5b8def, 0x2fa29a, 0xd28b2f, 0x9b6bd6, 0xd65a7a, 0x6c9a3a, 0x3a86a8, 0xa87b3a];

/* ------------------------------------------------------------------ set-up */

function init() {
  const wrap = document.getElementById("m3dWrap");
  const canvas = document.getElementById("m3dCanvas");
  const r = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
  r.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  r.shadowMap.enabled = true;
  r.shadowMap.type = THREE.PCFSoftShadowMap;
  r.localClippingEnabled = true;
  M.renderer = r;
  M.scene = new THREE.Scene();
  M.camera = new THREE.PerspectiveCamera(40, 1, 0.05, 2000);
  M.camera.position.set(30, 25, 30);
  M.controls = new OrbitControls(M.camera, canvas);
  M.controls.enableDamping = true;
  M.controls.dampingFactor = 0.12;
  M.controls.screenSpacePanning = true;
  M.controls.zoomToCursor = true;
  M.controls.maxPolarAngle = Math.PI * 0.98;

  M.scene.add(new THREE.HemisphereLight(0xffffff, 0x7d7464, 0.85));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.bias = -0.0004;
  sun.shadow.normalBias = 0.02;
  M.sun = sun;
  M.scene.add(sun, sun.target);
  M.scene.add(new THREE.AmbientLight(0xffffff, 0.25));

  const marker = new THREE.Mesh(new THREE.RingGeometry(0.18, 0.28, 32), new THREE.MeshBasicMaterial({ color: 0xf59e0b, side: THREE.DoubleSide, depthTest: false, transparent: true }));
  marker.rotation.x = -Math.PI / 2;
  marker.renderOrder = 10;
  marker.visible = false;
  M.marker = marker;
  const segMark = new THREE.Mesh(new THREE.BoxGeometry(1, 0.06, 0.25), new THREE.MeshBasicMaterial({ color: 0xf59e0b, depthTest: false, transparent: true, opacity: 0.85 }));
  segMark.visible = false;
  segMark.renderOrder = 10;
  M.segMark = segMark;
  const bayMark = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ color: 0xf59e0b, side: THREE.DoubleSide, depthTest: false, transparent: true, opacity: 0.25 }));
  bayMark.rotation.x = -Math.PI / 2;
  bayMark.visible = false;
  bayMark.renderOrder = 10;
  M.bayMark = bayMark;
  M.scene.add(marker, segMark, bayMark);

  new ResizeObserver(resize).observe(wrap);
  new MutationObserver(() => { applyTheme(); if (M.data) build(); }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  applyTheme();
  bindUI();
  resize();
}

function applyTheme() {
  M.scene.background = new THREE.Color(dark() ? 0x11151b : 0xeef0f4);
}

function resize() {
  const wrap = document.getElementById("m3dWrap");
  const w = wrap.clientWidth, h = wrap.clientHeight;
  if (!w || !h) return;
  M.renderer.setSize(w, h, false);
  M.camera.aspect = w / h;
  M.camera.updateProjectionMatrix();
}

function loop() {
  if (!M.running) return;
  M.controls.update();
  M.renderer.render(M.scene, M.camera);
  requestAnimationFrame(loop);
}

/* ------------------------------------------------------------------ entry points */

async function render3D() {
  if (!M.renderer) init();
  M.running = true;
  resize();
  requestAnimationFrame(loop);
  await reload();
}

async function reload() {
  if (M.loading) return;
  M.loading = true;
  document.getElementById("m3dLoading").hidden = false;
  try {
    M.data = await api("GET", "/api/model3d");
    if (M.workLevel >= M.data.levels.length) M.workLevel = 0;
    build();
    renderRail();
    if (!M.fitted) { view("iso"); M.fitted = true; }
    if (M.sel) { M.sel = findItem(M.sel); highlight(); }          // the same member, as it is now
    renderSide();
  } catch (e) { toast(e.message, true); }
  finally { M.loading = false; document.getElementById("m3dLoading").hidden = true; }
}

window.render3D = render3D;
window.reload3D = () => { if (M.renderer && S.step === "model") reload(); };
window.stop3D = () => { M.running = false; };
M.screenAt = (x, y, z) => {                                              // a plan point on screen, for the tests
  const v = W(x, y, z).project(M.camera), r = M.renderer.domElement.getBoundingClientRect();
  return [r.left + (v.x + 1) / 2 * r.width, r.top + (1 - v.y) / 2 * r.height];
};
M.select = (it) => { M.sel = it; highlight(); renderSide(); };          // the engineer's click, for the tests

/* ------------------------------------------------------------------ building the scene */

function clearRoot() {
  if (!M.root) return;
  M.root.traverse((o) => { if (o.geometry) o.geometry.dispose(); if (o.material) [].concat(o.material).forEach((m) => { if (m.map) m.map.dispose(); m.dispose(); }); });
  M.scene.remove(M.root);
}

function material(tone, opts = {}) {
  return new THREE.MeshStandardMaterial({ color: tone, roughness: 0.86, metalness: 0.0, ...opts });
}

const edgeMat = () => new THREE.LineBasicMaterial({ color: dark() ? 0x0b0d10 : 0x3b4250, transparent: true, opacity: dark() ? 0.55 : 0.42 });

function solid(geom, tone, item, group, opts = {}) {
  const mesh = new THREE.Mesh(geom, material(tone, opts.mat || {}));
  mesh.castShadow = opts.shadow !== false;
  mesh.receiveShadow = true;
  if (opts.offset) { mesh.material.polygonOffset = true; mesh.material.polygonOffsetFactor = opts.offset; mesh.material.polygonOffsetUnits = opts.offset; }
  const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geom, 25), edgeMat());
  if (opts.mat && opts.mat.transparent) { edges.material.opacity *= 0.6; }
  mesh.add(edges);
  if (item) { mesh.userData.item = item; mesh.userData.tone = tone; M.pick.push(mesh); }
  group.add(mesh);
  return mesh;
}

/* a box between plan corners and two levels, mm */
function box(x0, y0, x1, y1, z0, z1, tone, item, group, opts) {
  const w = Math.max(Math.abs(x1 - x0), 1) / 1000, d = Math.max(Math.abs(y1 - y0), 1) / 1000, h = Math.max(z1 - z0, 1) / 1000;
  const g = new THREE.BoxGeometry(w, h, d);
  const m = solid(g, tone, item, group, opts);
  m.position.copy(W((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2));
  return m;
}

/* a bar of section w × h from plan point a to b, top at z1 (beams, walls, ground beams) */
function bar(a, b, w, z0, z1, tone, item, group, opts) {
  const dx = b[0] - a[0], dy = b[1] - a[1], len = Math.hypot(dx, dy);
  const g = new THREE.BoxGeometry(len / 1000, (z1 - z0) / 1000, w / 1000);
  const m = solid(g, tone, item, group, opts);
  m.position.copy(W((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (z0 + z1) / 2));
  m.rotation.y = Math.atan2(dy, dx);
  return m;
}

function toneFor(kind, item) {
  if (M.colour === "design" && "ok" in (item.data || {})) {
    const ok = item.data.ok;
    return ok === true ? RESULT.ok : ok === false ? RESULT.fail : RESULT.none;
  }
  if (M.colour === "level" && item.level != null) return LEVEL_TONES[item.level % LEVEL_TONES.length];
  return TONES[kind];
}

function build() {
  const d = M.data;
  clearRoot();
  M.pick = [];
  M.groups = {};
  const root = new THREE.Group();
  M.root = root;
  M.scene.add(root);
  if (!d || !d.grid) return;
  const grp = (name) => { const g = new THREE.Group(); g.name = name; root.add(g); M.groups[name] = g; return g; };

  d.levels.forEach((lv, k) => {
    const cols = grp(`columns${k}`), beams = grp(`beams${k}`), slabs = grp(`slabs${k}`);
    for (const c of lv.columns) {
      const it = { kind: "column", level: k, data: c };
      box(c.x - c.b / 2, c.y - c.h / 2, c.x + c.b / 2, c.y + c.h / 2, c.z0, c.z1, toneFor("column", it), it, cols, { offset: -2 });
    }
    for (const b of lv.beams) {
      const it = { kind: "beam", level: k, data: b };
      bar(b.a, b.b, b.w, b.z1 - b.h, b.z1, toneFor("beam", it), it, beams, { offset: -1 });
    }
    for (const s of lv.slabs) {
      const it = { kind: "slab", level: k, data: s };
      const tone = toneFor("slab", it);
      // one solid per panel: the bays it covers, merged where they share edges (outer edges only drawn)
      for (const r of s.rects) box(r[0], r[1], r[2], r[3], s.z1 - s.t, s.z1, tone, it, slabs, { offset: 1 });
    }
  });

  const walls = grp("walls");
  for (const w of d.walls || []) {
    const it = { kind: "wall", level: w.storey, data: w };
    const m = bar(w.a, w.b, w.t, w.z0, w.z1, M.colour === "level" ? LEVEL_TONES[w.storey % LEVEL_TONES.length] : TONES.wall, it, walls,
      { mat: { transparent: true, opacity: 0.42, depthWrite: false }, shadow: false });
    m.userData.storey = w.storey;
    m.renderOrder = 2;
  }

  const stairs = grp("stairs");
  for (const st of d.stairs || []) {
    const lk = d.levels.findIndex((l) => l.name === st.level);
    const it = { kind: "stair", level: lk, data: st };
    const tone = M.colour === "design" ? (st.ok ? RESULT.ok : RESULT.fail) : M.colour === "level" ? LEVEL_TONES[Math.max(lk, 0) % LEVEL_TONES.length] : TONES.stair;
    for (const f of st.flights) {
      const shape = new THREE.Shape(f.profile.map(([s, z]) => new THREE.Vector2(s / 1000, z / 1000)));
      const g = new THREE.ExtrudeGeometry(shape, { depth: f.width / 1000, bevelEnabled: false });
      const m = solid(g, tone, it, stairs);
      const X = new THREE.Vector3(f.along[0], 0, -f.along[1]), Y = new THREE.Vector3(0, 1, 0), Z = new THREE.Vector3(f.across[0], 0, -f.across[1]);
      const mat = new THREE.Matrix4().makeBasis(X, Y, Z);
      mat.setPosition(W(...f.origin));
      m.matrixAutoUpdate = false;
      m.matrix.copy(mat);
      m.userData.stairOf = lk;
    }
    for (const l of st.landings) {
      let m;
      if (l.poly) {                       // a winder: its tread on plan, swept down by the waist
        const shape = new THREE.Shape(l.poly.map(([x, y]) => new THREE.Vector2(x / 1000, y / 1000)));
        m = solid(new THREE.ExtrudeGeometry(shape, { depth: l.t / 1000, bevelEnabled: false }), tone, it, stairs);
        m.rotation.x = -Math.PI / 2;
        m.position.y = (l.z1 - l.t) / 1000;
      } else m = box(l.rect[0], l.rect[1], l.rect[2], l.rect[3], l.z1 - l.t, l.z1, tone, it, stairs);
      m.userData.stairOf = lk;
    }
  }

  const fdg = grp("foundation");
  const f = d.foundation;
  if (f) {
    const fk = (kind, data) => ({ kind, level: -1, data, foundation: true });
    const tone = (kind, data) => M.colour === "design" ? (data.ok === false ? RESULT.fail : RESULT.ok) : TONES[kind];
    for (const p of f.pads) box(p.x0, p.y0, p.x1, p.y1, p.z0, p.z1, tone("pad", p), fk("pad", p), fdg);
    for (const c of f.combined) box(c.x0, c.y0, c.x1, c.y1, c.z0, c.z1, tone("pad", c), fk("combined", c), fdg);
    for (const s of f.strips) box(s.x0, s.y0, s.x1, s.y1, s.z0, s.z1, tone("strip", s), fk("strip", s), fdg);
    for (const b of f.beams) bar(b.a, b.b, b.w, b.z1 - b.h, b.z1, tone("gbeam", b), fk("gbeam", b), fdg);
    if (f.raft) {
      const r = f.raft;
      box(r.x0, r.y0, r.x1, r.y1, r.z0, r.z1, tone("raft", r), fk("raft", r), fdg);
      for (const dr of r.drops) box(dr.x0, dr.y0, dr.x1, dr.y1, dr.z0, r.z0 + 1, tone("raft", r), fk("raft", r), fdg);
    }
    for (const c of f.caps) {
      box(c.x0, c.y0, c.x1, c.y1, c.z0, c.z1, tone("cap", c), fk("cap", c), fdg);
      for (const p of c.piles) {
        const g = new THREE.CylinderGeometry(p.d / 2000, p.d / 2000, (p.z1 - p.z0) / 1000, 24);
        const m = solid(g, TONES.pile, fk("pile", { ...p, cap: c.name, n: c.n }), fdg);
        m.position.copy(W(p.x, p.y, (p.z0 + p.z1) / 2));
      }
    }
  }
  const gs = grp("groundslab");
  if (d.ground) {
    const it = { kind: "groundslab", level: -1, data: d.ground };
    for (const r of d.ground.rects) box(r[0], r[1], r[2], r[3], d.ground.z0, d.ground.z1, TONES.groundslab, it, gs, { offset: 2 });
  }

  buildGrid(grp("grid"));
  buildGround(grp("ground"));
  buildLabels(grp("labels"));
  frameSun();
  applyVisibility();
  highlight();
}

function extentsMM() {
  const g = M.data.grid;
  const xs = g.v.map((a) => a.pos), ys = g.h.map((a) => a.pos);
  return { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
}

function textSprite(text, opts = {}) {
  const c = document.createElement("canvas");
  const size = 128;
  c.width = opts.wide ? size * 4 : size; c.height = size;
  const x = c.getContext("2d");
  if (opts.bubble) {
    x.fillStyle = dark() ? "#181c23" : "#ffffff";
    x.strokeStyle = dark() ? "#ff6f66" : "#e0463f";
    x.lineWidth = 7;
    x.beginPath(); x.arc(size / 2, size / 2, size / 2 - 6, 0, Math.PI * 2); x.fill(); x.stroke();
  }
  x.fillStyle = opts.colour || (dark() ? "#e6e9ef" : "#16191f");
  x.font = `600 ${opts.bubble ? (text.length > 2 ? 40 : 54) : 52}px Segoe UI, Arial, sans-serif`;
  x.textAlign = "center"; x.textBaseline = "middle";
  x.fillText(text, c.width / 2, size / 2 + 2);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, depthTest: opts.depthTest !== false, transparent: true }));
  const k = opts.scale || 0.9;
  s.scale.set(k * (c.width / size), k, 1);
  s.renderOrder = 5;
  return s;
}

function workZ() {
  const lv = M.data.levels[M.workLevel];
  return M.tool === "select" || !lv ? 0 : lv.z;
}

function buildGrid(group) {
  const g = M.data.grid, e = extentsMM(), pad = 2500;
  const pts = [];
  for (const a of g.v) pts.push(W(a.pos, e.y0 - pad, 0), W(a.pos, e.y1 + pad, 0));
  for (const a of g.h) pts.push(W(e.x0 - pad, a.pos, 0), W(e.x1 + pad, a.pos, 0));
  const geom = new THREE.BufferGeometry().setFromPoints(pts);
  const lines = new THREE.LineSegments(geom, new THREE.LineDashedMaterial({ color: dark() ? 0xff6f66 : 0xe0463f, dashSize: 0.6, gapSize: 0.25, transparent: true, opacity: 0.8 }));
  lines.computeLineDistances();
  group.add(lines);
  const r = 0.55;
  for (const a of g.v) for (const y of [e.y0 - pad - r * 1000, e.y1 + pad + r * 1000]) { const s = textSprite(a.label, { bubble: true, scale: 1.1 }); s.position.copy(W(a.pos, y, 0)); group.add(s); }
  for (const a of g.h) for (const x of [e.x0 - pad - r * 1000, e.x1 + pad + r * 1000]) { const s = textSprite(a.label, { bubble: true, scale: 1.1 }); s.position.copy(W(x, a.pos, 0)); group.add(s); }
  group.position.y = workZ() / 1000 + 0.005;
}

function buildGround(group) {
  const e = extentsMM(), pad = 8000;
  const ngl = M.data.levels_z ? M.data.levels_z.ngl : -600;
  const w = (e.x1 - e.x0 + 2 * pad) / 1000, d = (e.y1 - e.y0 + 2 * pad) / 1000;
  const m = new THREE.Mesh(new THREE.PlaneGeometry(w, d), new THREE.MeshStandardMaterial({ color: TONES.ground, transparent: true, opacity: 0.55, roughness: 1, depthWrite: false, side: THREE.DoubleSide }));
  m.rotation.x = -Math.PI / 2;
  m.position.copy(W((e.x0 + e.x1) / 2, (e.y0 + e.y1) / 2, ngl));
  m.receiveShadow = true;
  group.add(m);
}

function buildLabels(group) {
  const d = M.data;
  const add = (text, p) => { const s = textSprite(text, { wide: true, scale: 0.55, colour: dark() ? "#a9c1ff" : "#1740a8" }); s.position.copy(p); group.add(s); return s; };
  d.levels.forEach((lv, k) => {
    for (const c of lv.columns) add(c.id, W(c.x, c.y, (c.z0 + c.z1) / 2)).userData.level = k;
    for (const b of lv.beams) add(b.id, W((b.a[0] + b.b[0]) / 2, (b.a[1] + b.b[1]) / 2, b.z1 + 250)).userData.level = k;
    for (const s of lv.slabs) {
      const r = s.rects[Math.floor(s.rects.length / 2)];
      add(`${s.id} (${s.t})`, W((r[0] + r[2]) / 2, (r[1] + r[3]) / 2, s.z1 + 250)).userData.level = k;
    }
  });
  for (const st of d.stairs || []) add(st.name, W((st.box[0] + st.box[2]) / 2, (st.box[1] + st.box[3]) / 2, (st.z0 + st.z1) / 2 + 600)).userData.level = d.levels.findIndex((l) => l.name === st.level);
  if (d.foundation) for (const p of d.foundation.pads) add(p.type, W((p.x0 + p.x1) / 2, (p.y0 + p.y1) / 2, p.z1 + 200)).userData.level = -1;
}

function frameSun() {
  const b = new THREE.Box3().setFromObject(M.root);
  if (b.isEmpty()) return;
  const c = b.getCenter(new THREE.Vector3()), s = b.getSize(new THREE.Vector3()), r = Math.max(s.x, s.y, s.z) * 0.75 + 2;
  M.sun.position.set(c.x - r * 0.6, c.y + r * 1.2, c.z + r * 0.9);
  M.sun.target.position.copy(c);
  const cam = M.sun.shadow.camera;
  cam.left = -r; cam.right = r; cam.top = r; cam.bottom = -r; cam.near = 0.1; cam.far = r * 4;
  cam.updateProjectionMatrix();
}

/* ------------------------------------------------------------------ what is shown */

function applyVisibility() {
  const d = M.data, s = M.show;
  if (!d) return;
  const up = M.upTo < 0 ? d.levels.length - 1 : M.upTo;
  d.levels.forEach((_, k) => {
    const on = k <= up;
    M.groups[`columns${k}`].visible = s.columns && on;
    M.groups[`beams${k}`].visible = s.beams && on;
    M.groups[`slabs${k}`].visible = s.slabs && on;
  });
  M.groups.walls.visible = s.walls;
  M.groups.walls.children.forEach((m) => { m.visible = m.userData.storey <= up; });
  M.groups.stairs.visible = s.stairs;
  M.groups.stairs.children.forEach((m) => { m.visible = (m.userData.stairOf ?? 0) <= up; });
  M.groups.foundation.visible = s.foundation;
  M.groups.groundslab.visible = s.groundslab;
  M.groups.grid.visible = s.grid || M.tool !== "select";
  M.groups.ground.visible = s.ground;
  M.groups.labels.visible = s.labels;
  M.groups.labels.children.forEach((m) => { m.visible = (m.userData.level ?? -1) <= up; });
}

/* ------------------------------------------------------------------ camera */

function view(which) {
  const b = new THREE.Box3();
  M.root.traverse((o) => { if (o.isMesh && o.visible && o.parent && o.parent.visible && o.parent.name !== "ground") b.expandByObject(o); });
  if (b.isEmpty()) b.setFromObject(M.root);
  if (b.isEmpty()) return;
  const c = b.getCenter(new THREE.Vector3()), s = b.getSize(new THREE.Vector3());
  const r = Math.max(s.length() / 2, 3);
  const dist = r / Math.sin((M.camera.fov * Math.PI) / 360) * 1.12;
  const dirs = { iso: [-0.62, 0.52, 0.58], top: [0, 1, 0.0001], front: [0, 0.08, 1], side: [1, 0.08, 0], back: [0, 0.08, -1] };
  const v = new THREE.Vector3(...(dirs[which] || dirs.iso)).normalize();
  M.camera.up.set(0, 1, 0);
  if (which === "top") M.camera.up.set(0, 0, -1);
  M.camera.position.copy(c).addScaledVector(v, dist);
  M.camera.near = Math.max(dist / 500, 0.02);
  M.camera.far = dist * 20;
  M.camera.updateProjectionMatrix();
  M.controls.target.copy(c);
  M.controls.update();
}

function zoomToItem(it) {
  const mesh = M.pick.find((m) => sameItem(m.userData.item, it));
  if (!mesh) return;
  const b = new THREE.Box3();
  M.pick.filter((m) => sameItem(m.userData.item, it)).forEach((m) => b.expandByObject(m));
  const c = b.getCenter(new THREE.Vector3());
  const r = Math.max(b.getSize(new THREE.Vector3()).length(), 3);
  const dir = M.camera.position.clone().sub(M.controls.target).normalize();
  M.controls.target.copy(c);
  M.camera.position.copy(c).addScaledVector(dir, r * 1.8);
}

/* ------------------------------------------------------------------ picking */

function pointer(ev) {
  const r = M.renderer.domElement.getBoundingClientRect();
  return new THREE.Vector2(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
}

function visibleChain(o) { for (let p = o; p; p = p.parent) if (!p.visible) return false; return true; }

function pickAt(ev) {
  M.ray.setFromCamera(pointer(ev), M.camera);
  const hits = M.ray.intersectObjects(M.pick.filter(visibleChain), false);
  // the walls are see-through: anything solid behind one is what the engineer is pointing at
  const solidHit = hits.find((h) => h.object.userData.item.kind !== "wall");
  return (solidHit || hits[0] || {}).object ? (solidHit || hits[0]).object.userData.item : null;
}

function keyOf(it) {
  if (!it) return "";
  const d = it.data || {};
  return `${it.kind}|${it.level}|${d.key || d.id || d.name || d.ref || ""}|${d.a ? d.a.join(",") + d.b.join(",") : ""}|${d.x0 ?? ""},${d.y0 ?? ""}`;
}
const sameItem = (a, b) => a && b && keyOf(a) === keyOf(b);

function findItem(it) {
  const m = M.pick.find((x) => sameItem(x.userData.item, it));
  return m ? m.userData.item : null;
}

function highlight() {
  for (const m of M.pick) {
    const it = m.userData.item;
    const on = sameItem(it, M.sel), hov = !on && sameItem(it, M.hover);
    m.material.emissive = new THREE.Color(on ? 0xf59e0b : hov ? 0x5b8cff : 0x000000);
    m.material.emissiveIntensity = on ? 0.55 : hov ? 0.25 : 0;
  }
}

/* the work plane (a level's slab top) under the pointer, as plan mm */
function planAt(ev) {
  M.ray.setFromCamera(pointer(ev), M.camera);
  const plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), -workZ() / 1000);
  const p = new THREE.Vector3();
  if (!M.ray.ray.intersectPlane(plane, p)) return null;
  return [p.x * 1000, -p.z * 1000];
}

function reach() {
  return Math.max(250, M.camera.position.distanceTo(M.controls.target) * 1000 * 0.025);
}

function nearestNode3(pt) {
  const g = S.snap.grid;
  let best = null;
  g.v.forEach((a, i) => g.h.forEach((b, j) => {
    const dd = Math.hypot(a.pos - pt[0], b.pos - pt[1]);
    if (dd < reach() && (!best || dd < best.d)) best = { i, j, d: dd };
  }));
  return best;
}

function nearestSeg3(pt) {
  const g = S.snap.grid;
  let best = null;
  const lim = reach() * 0.8;
  g.v.forEach((a, i) => { for (let j = 0; j + 1 < g.h.length; j++) {
    const y0 = g.h[j].pos, y1 = g.h[j + 1].pos;
    if (pt[1] < y0 || pt[1] > y1) continue;
    const dd = Math.abs(pt[0] - a.pos);
    if (dd < lim && (!best || dd < best.d)) best = { a: [i, j], b: [i, j + 1], d: dd };
  } });
  g.h.forEach((b, j) => { for (let i = 0; i + 1 < g.v.length; i++) {
    const x0 = g.v[i].pos, x1 = g.v[i + 1].pos;
    if (pt[0] < x0 || pt[0] > x1) continue;
    const dd = Math.abs(pt[1] - b.pos);
    if (dd < lim && (!best || dd < best.d)) best = { a: [i, j], b: [i + 1, j], d: dd };
  } });
  return best;
}

function bayAt3(pt) {
  const g = S.snap.grid;
  for (let i = 0; i + 1 < g.v.length; i++) for (let j = 0; j + 1 < g.h.length; j++)
    if (pt[0] > g.v[i].pos && pt[0] < g.v[i + 1].pos && pt[1] > g.h[j].pos && pt[1] < g.h[j + 1].pos) return [i, j];
  return null;
}

function showToolMarker(ev) {
  M.marker.visible = M.segMark.visible = M.bayMark.visible = false;
  if (M.tool === "select" || !S.snap || !S.snap.grid) return null;
  const pt = planAt(ev);
  if (!pt) return null;
  const g = S.snap.grid, z = workZ() + 30;
  if (M.tool === "column") {
    const n = nearestNode3(pt);
    if (!n) return null;
    M.marker.position.copy(W(g.v[n.i].pos, g.h[n.j].pos, z));
    M.marker.visible = true;
    return { text: `${ref(n.i, n.j)}: click to add or remove a column`, n };
  }
  if (M.tool === "beam") {
    const sg = nearestSeg3(pt);
    if (!sg) return null;
    const a = [g.v[sg.a[0]].pos, g.h[sg.a[1]].pos], b = [g.v[sg.b[0]].pos, g.h[sg.b[1]].pos];
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]) / 1000;
    M.segMark.scale.set(len, 1, 1);
    M.segMark.position.copy(W((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, z));
    M.segMark.rotation.y = Math.atan2(b[1] - a[1], b[0] - a[0]);
    M.segMark.visible = true;
    return { text: `${ref(...sg.a)} to ${ref(...sg.b)}: click to add or remove a beam`, sg };
  }
  if (M.tool === "slab") {
    const bay = bayAt3(pt);
    if (!bay) return null;
    const [i, j] = bay, x0 = g.v[i].pos, x1 = g.v[i + 1].pos, y0 = g.h[j].pos, y1 = g.h[j + 1].pos;
    M.bayMark.scale.set((x1 - x0) / 1000, (y1 - y0) / 1000, 1);
    M.bayMark.position.copy(W((x0 + x1) / 2, (y0 + y1) / 2, z));
    M.bayMark.visible = true;
    return { text: `Bay ${bayName(i, j)}: click to add or remove the slab`, bay };
  }
  return null;
}

/* ------------------------------------------------------------------ edits */

async function edit3(body, level = M.workLevel) {
  const lv = M.data.levels[level];
  if (!lv) return;
  try {
    setSnap(await api("POST", "/api/ga/edit", { level: lv.plan_id, ...body }));
    await reload();
  } catch (e) { toast(e.message, true); }
}

async function decide(body) {
  try {
    const r = await api("POST", "/api/design/decide", body);
    setSnap(r);
    await reload();
  } catch (e) { toast(e.message, true); }
}

function toolClick(ev) {
  const t = showToolMarker(ev);
  if (!t) return;
  const g = S.snap.grid;
  if (M.tool === "column") edit3({ op: "column", ref: ref(t.n.i, t.n.j) });
  else if (M.tool === "beam") edit3({ op: "beam", from: ref(...t.sg.a), to: ref(...t.sg.b) });
  else if (M.tool === "slab") edit3({ op: "slab", bay: bayName(...t.bay) });
  void g;
}

function setTool3(t) {
  M.tool = t;
  document.querySelectorAll("#m3dTools [data-tool]").forEach((b) => b.classList.toggle("active", b.dataset.tool === t));
  const hint = document.getElementById("m3dHint");
  const lv = M.data && M.data.levels[M.workLevel];
  hint.textContent = t === "select" ? "Drag to orbit · right-drag or Shift-drag to pan · wheel to zoom · click a member to see and change it"
    : `${t === "column" ? "Click a grid intersection to add or remove a column" : t === "beam" ? "Click a grid segment to add or remove a beam" : "Click a bay to add or remove its slab"} on the ${lv ? lv.name.toLowerCase() : ""} level (choose the level on the left)`;
  M.marker.visible = M.segMark.visible = M.bayMark.visible = false;
  M.renderer.domElement.style.cursor = t === "select" ? "" : "crosshair";
  if (M.data) { M.groups.grid && (M.groups.grid.position.y = workZ() / 1000 + 0.005); applyVisibility(); }
}

/* ------------------------------------------------------------------ the rail (left) */

function renderRail() {
  const d = M.data, el = document.getElementById("m3dRail");
  if (!d || !d.levels.length) { el.innerHTML = `<div class="muted small">There is no GA yet.</div>`; return; }
  const lvRows = d.levels.map((lv, k) => `<label class="m3d-level ${k === M.workLevel ? "on" : ""}" data-k="${k}">
      <input type="radio" name="m3dWork" value="${k}" ${k === M.workLevel ? "checked" : ""}>
      <span class="nm">${esc(lv.name)}</span><span class="z">+${(lv.z / 1000).toFixed(3)}</span></label>`).reverse().join("");
  const shows = [["columns", "Columns", TONES.column], ["beams", "Beams", TONES.beam], ["slabs", "Slabs", TONES.slab], ["walls", "Walls", TONES.wall],
    ["stairs", "Staircases", TONES.stair], ["foundation", "Foundations", TONES.pad], ["groundslab", "Ground floor slab", TONES.groundslab],
    ["grid", "Grid", 0xe0463f], ["ground", "Natural ground", TONES.ground], ["labels", "Labels", 0x2256d6]];
  const hex = (n) => "#" + n.toString(16).padStart(6, "0");
  const upOpts = [`<option value="-1" ${M.upTo < 0 ? "selected" : ""}>All levels</option>`].concat(d.levels.map((lv, k) => `<option value="${k}" ${M.upTo === k ? "selected" : ""}>Up to the ${esc(lv.name.toLowerCase())}</option>`)).join("");
  el.innerHTML = `
    <h3>Levels</h3>
    <div class="m3d-levels">${lvRows}
      <div class="m3d-level fixed"><span class="nm">Ground floor</span><span class="z">±0.000</span></div>
      <div class="m3d-level fixed"><span class="nm">Top of footings</span><span class="z">${(d.levels_z.top_of_footings / 1000).toFixed(3)}</span></div>
    </div>
    <div class="small muted" style="margin:6px 2px 0">The level ticked is the one the Column, Beam and Slab tools work on.</div>
    <h3>Show</h3>
    <select id="m3dUpTo" class="wide-select">${upOpts}</select>
    <div class="toggles" style="margin-top:8px">${shows.map(([k, label, c]) => `<label><input type="checkbox" data-show="${k}" ${M.show[k] ? "checked" : ""}><span class="sw" style="background:${hex(c)}"></span>${label}</label>`).join("")}</div>
    <h3>Colour by</h3>
    <div class="seg" id="m3dColour">${[["material", "Element"], ["design", "Design"], ["level", "Level"]].map(([k, l]) => `<button data-c="${k}" class="${M.colour === k ? "on" : ""}">${l}</button>`).join("")}</div>
    ${M.colour === "design" ? `<div class="m3d-legend"><span><i style="background:${hex(RESULT.ok)}"></i>Passes BS 8110</span><span><i style="background:${hex(RESULT.fail)}"></i>Fails</span><span><i style="background:${hex(RESULT.none)}"></i>Not designed yet</span></div>` : ""}
    ${d.notes && d.notes.length ? `<div class="m3d-notes">${d.notes.map((n) => `<div class="issue info"><span class="ic">i</span><div class="m">${esc(n)}</div></div>`).join("")}</div>` : ""}
    <div class="rail-foot small muted">${count(d)}</div>`;
  el.querySelectorAll("input[name=m3dWork]").forEach((r) => r.onchange = () => { M.workLevel = +r.value; renderRail(); setTool3(M.tool); });
  el.querySelectorAll("[data-show]").forEach((c) => c.onchange = () => { M.show[c.dataset.show] = c.checked; applyVisibility(); });
  el.querySelector("#m3dUpTo").onchange = (e) => { M.upTo = +e.target.value; applyVisibility(); };
  el.querySelectorAll("#m3dColour button").forEach((b) => b.onclick = () => { M.colour = b.dataset.c; build(); renderRail(); });
}

function count(d) {
  const n = (f) => d.levels.reduce((a, lv) => a + f(lv), 0);
  const parts = [`${n((l) => l.columns.length)} columns`, `${n((l) => l.beams.length)} beams`, `${n((l) => l.slabs.length)} slab panels`,
    `${(d.stairs || []).length} stair${(d.stairs || []).length === 1 ? "" : "s"}`];
  if (d.foundation) parts.push(`${d.foundation.system === "pads" ? `${d.foundation.pads.length} pads, ${d.foundation.strips.length} strips` : d.foundation.system}`);
  return parts.join(" · ");
}

/* ------------------------------------------------------------------ the side panel (right) */

const fmt = (v) => Math.round(v).toLocaleString("en-GB");

function opts(vals, cur, label = (v) => v) {
  return [...new Set([...vals, cur])].sort((a, b) => a - b).map((v) => `<option value="${v}" ${v === cur ? "selected" : ""}>${label(v)}</option>`).join("");
}
const colLong = (b) => { if (b === 225) return [225, 300, 350, 450]; const out = []; for (let h = b; h <= 4 * b; h += 50) out.push(h); return out; };

function designBlock(o) {
  if (o.stale) return `<dt>Design</dt><dd class="muted">Resized since the design ran. Run the design again.</dd>`;
  if (o.ok == null) return `<dt>Design</dt><dd class="muted">Not designed yet (Design step).</dd>`;
  return `<dt>Design</dt><dd><b style="color:var(${o.ok ? "--ok" : "--err"})">${o.ok ? "Passes" : "Fails"}</b>${o.ratio != null ? ` · utilisation ${(+o.ratio).toFixed(2)}` : ""}</dd>
    ${o.forces ? `<dt>Forces</dt><dd>${esc(o.forces)}</dd>` : ""}${o.bars ? `<dt>Bars</dt><dd>${esc(o.bars)}</dd>` : ""}
    ${o.suggest ? `<dt>Needs</dt><dd>${o.suggest.join(" × ")} mm</dd>` : ""}
    ${(o.problems || []).map((p) => `<dt></dt><dd class="small" style="color:var(--err)">${esc(p)}</dd>`).join("")}`;
}

function renderSide() {
  const el = document.getElementById("m3dSide");
  const it = M.sel;
  if (!it) {
    el.innerHTML = `<div class="details"><div class="empty-d">Click a column, beam, slab, stair or footing to see it here and change it.<br><br>
      Use the <b>Column</b>, <b>Beam</b> and <b>Slab</b> tools to add or remove members on the level ticked on the left.</div></div>`;
    return;
  }
  const o = it.data, lv = M.data.levels[it.level];
  let body = "", acts = "";
  if (it.kind === "column") {
    const w = Math.min(o.b, o.h), l = Math.max(o.b, o.h);
    body = `<div class="kind">Column · ${esc(lv.name)} framing</div><h2>${esc(o.id)}</h2><dl>
      <dt>Grid</dt><dd>${esc(o.ref)}</dd><dt>Size</dt><dd>${o.b} × ${o.h} mm</dd>
      <dt>Runs</dt><dd>${(o.z0 / 1000).toFixed(3)} to ${(o.z1 / 1000).toFixed(3)} m (${fmt(o.z1 - o.z0)} mm)</dd>
      ${o.stacked === false ? `<dt>Below</dt><dd style="color:var(--warn)">No column below: it needs a transfer beam</dd>` : ""}
      ${designBlock(o)}</dl>
      <h3>Change the size</h3><div class="size-edit"><select id="m3W">${opts([225, 250, 300, 350, 400, 450, 500, 550, 600], w)}</select><span class="x">×</span>
      <select id="m3L">${opts(colLong(w), l)}</select><select id="m3Ax"><option value="x" ${o.b >= o.h ? "selected" : ""}>along x</option><option value="y" ${o.b < o.h ? "selected" : ""}>along y</option></select>
      <button class="btn small" id="m3Set">Set</button></div>`;
    acts = `<button class="btn small" id="m3Del" style="color:var(--err)">Remove</button>`;
  } else if (it.kind === "beam") {
    const wallRule = it.level === 0;
    const hasWall = wallRule && !(M.data.no_wall || []).includes(o.key);
    body = `<div class="kind">Beam · ${esc(lv.name)} framing</div><h2>${esc(o.id)}</h2><dl>
      <dt>Runs</dt><dd>${esc(o.from)} to ${esc(o.to)}</dd><dt>Span</dt><dd>${(o.span / 1000).toFixed(2)} m${o.cantilever ? " (cantilever)" : ""}</dd>
      <dt>Size</dt><dd>${o.w} × ${o.h} mm</dd><dt>Soffit</dt><dd>${((o.z1 - o.h) / 1000).toFixed(3)} m</dd>
      ${designBlock(o)}</dl>
      <h3>Change the size</h3><div class="size-edit"><select id="m3B">${opts([225, 250, 300, 350], o.w)}</select><span class="x">×</span>
      <select id="m3H">${opts([300, 450, 600, 750, 900], o.h, (v) => v === 900 ? "900 (last resort)" : v)}</select> mm <button class="btn small" id="m3Set">Set</button></div>
      ${wallRule ? `<label class="check" style="margin-top:12px"><input type="checkbox" id="m3Wall" ${hasWall ? "checked" : ""}> A wall stands under this beam (with its strip footing)</label>` : ""}`;
    acts = `<button class="btn small" id="m3Del" style="color:var(--err)">Remove</button>`;
  } else if (it.kind === "slab") {
    body = `<div class="kind">Slab panel · ${esc(lv.name)} framing</div><h2>${esc(o.id)}</h2><dl>
      <dt>Spans</dt><dd>${(o.lx / 1000).toFixed(2)} × ${(o.ly / 1000).toFixed(2)} m, ${esc(o.type)}</dd><dt>Thickness</dt><dd>${o.t} mm</dd>
      <dt>Use</dt><dd>${esc(o.use || "")}</dd><dt>Bays</dt><dd>${o.bays.length}</dd>
      ${o.ok == null ? `<dt>Design</dt><dd class="muted">Not designed yet</dd>` : `<dt>Design</dt><dd><b style="color:var(${o.ok ? "--ok" : "--err"})">${o.ok ? "Passes" : "Fails"}</b> · ${esc(o.summary || "")}</dd>`}</dl>
      <h3>Change the thickness</h3><div class="size-edit"><input type="number" id="m3T" value="${o.t}" min="100" max="400" step="25"> mm <button class="btn small" id="m3Set">Set</button></div>`;
    acts = `<button class="btn small" id="m3Del" style="color:var(--err)">Remove</button>`;
  } else if (it.kind === "wall") {
    const len = Math.hypot(o.b[0] - o.a[0], o.b[1] - o.a[1]);
    body = `<div class="kind">Blockwall</div><h2>${o.t} mm wall</h2><dl><dt>Length</dt><dd>${(len / 1000).toFixed(2)} m</dd>
      <dt>Height</dt><dd>${fmt(o.z1 - o.z0)} mm (${(o.z0 / 1000).toFixed(3)} to ${(o.z1 / 1000).toFixed(3)} m)</dd><dt>Storey</dt><dd>${o.storey === 0 ? "Ground" : `Under the ${esc(M.data.levels[o.storey].name.toLowerCase())} framing`}</dd></dl>
      <div class="why">${o.storey === 0 ? "Ground floor walls are the office's: one under every first-floor beam (untick the beam's wall to remove it), and the plan's walls on the grid lines." : "From the architectural plan of this storey."}</div>`;
  } else if (it.kind === "stair") {
    body = `<div class="kind">Staircase · ${esc(o.where)}</div><h2>${esc(o.name)}</h2><dl>
      <dt>Kind</dt><dd>${esc(o.kind)}</dd><dt>Rises</dt><dd>${(o.z0 / 1000).toFixed(3)} to ${(o.z1 / 1000).toFixed(3)} m</dd>
      <dt>Steps</dt><dd>${o.risers} risers of ${o.R} mm, going ${o.G} mm, pitch ${o.pitch}°</dd><dt>Waist</dt><dd>${o.waist} mm</dd>
      <dt>Flights</dt><dd>${o.flights.map((f) => `${f.n}: ${f.risers} risers, ${fmt(f.width)} wide${f.main ? `, ${f.main}` : ""}`).join("<br>")}</dd>
      ${o.main ? `<dt>Main bars</dt><dd>${esc(o.main)}</dd>` : ""}<dt>Design</dt><dd><b style="color:var(${o.ok ? "--ok" : "--err"})">${o.ok ? "Passes" : "Check"}</b></dd></dl>
      <h3>Structural scheme</h3><select id="m3Scheme" class="wide-select">${M.data.schemes.map((s) => `<option value="${s.key}" ${s.key === o.scheme ? "selected" : ""}>${esc(s.label)}</option>`).join("")}</select>
      ${(o.notes || []).map((n) => `<div class="issue warning" style="margin-top:8px"><span class="ic">!</span><div class="m">${esc(n)}</div></div>`).join("")}`;
  } else if (it.foundation) {
    const f = M.data.foundation;
    const sys = `<h3>Foundation system</h3><select id="m3Sys" class="wide-select">${M.data.systems.map((s) => `<option value="${s.key}" ${s.key === M.data.foundation_choice ? "selected" : ""}>${esc(s.label)}</option>`).join("")}</select>
      <div class="small muted" style="margin-top:4px">Studio's choice now: <b>${esc(f.system)}</b>${f.chosen_by === "engineer" ? " (set by you)" : ""}. The foundation is redesigned at once.</div>`;
    const names = { pad: "Pad footing", combined: "Combined footing", strip: "Strip footing", gbeam: "Ground beam", raft: "Raft", cap: "Pile cap", pile: "Pile" };
    let dl = "";
    if (it.kind === "pad") dl = `<dt>Column</dt><dd>${esc(o.ref)}</dd><dt>Base type</dt><dd>${esc(o.type)}</dd><dt>Size</dt><dd>${o.B} × ${o.Ly} × ${o.h} mm deep (${esc(o.shape)})</dd><dt>Bars</dt><dd>${esc(o.bars)} each way, bottom</dd><dt>Pressure</dt><dd>${o.p} kN/m² (service)</dd>`;
    else if (it.kind === "combined") dl = `<dt>Columns</dt><dd>${esc(o.under)}</dd><dt>Size</dt><dd>${fmt(o.x1 - o.x0)} × ${fmt(o.y1 - o.y0)} × ${o.h} mm</dd>`;
    else if (it.kind === "strip") dl = `<dt>Type</dt><dd>${esc(o.type)}</dd><dt>Section</dt><dd>${o.B} × ${o.h} mm, ${o.plain ? "plain concrete" : "reinforced"}</dd><dt>Length</dt><dd>${(Math.max(o.x1 - o.x0, o.y1 - o.y0) / 1000).toFixed(2)} m</dd>`;
    else if (it.kind === "gbeam") dl = `<dt>Kind</dt><dd>${o.kind === "strap" ? "Strap beam" : "Tie beam"}</dd><dt>Section</dt><dd>${o.w} × ${o.h} mm</dd>`;
    else if (it.kind === "raft") dl = `<dt>Size</dt><dd>${fmt(o.x1 - o.x0)} × ${fmt(o.y1 - o.y0)} × ${o.h} mm</dd>${o.drops.length ? `<dt>Thickened</dt><dd>under ${o.drops.length} columns</dd>` : ""}`;
    else if (it.kind === "cap") dl = `<dt>Piles</dt><dd>${o.n}</dd><dt>Size</dt><dd>${fmt(o.x1 - o.x0)} × ${fmt(o.y1 - o.y0)} × ${o.h} mm</dd>`;
    else if (it.kind === "pile") dl = `<dt>Cap</dt><dd>${esc(o.cap)}</dd><dt>Diameter</dt><dd>${o.d} mm</dd><dt>Length</dt><dd>Drawn 6 m: the length comes from the site investigation</dd>`;
    body = `<div class="kind">Foundation</div><h2>${names[it.kind] || "Footing"}${o.name ? ` ${esc(o.name)}` : ""}</h2><dl>${dl}
      ${o.ok === false ? `<dt>Design</dt><dd style="color:var(--err)"><b>Fails</b>: see the Design step</dd>` : `<dt>Design</dt><dd style="color:var(--ok)"><b>Passes</b></dd>`}</dl>${sys}`;
  } else if (it.kind === "groundslab") {
    body = `<div class="kind">Ground floor</div><h2>Ground floor slab</h2><dl><dt>Slab</dt><dd>150 mm with BRC mesh A142</dd><dt>On</dt><dd>${o.hardcore} mm hardcore on well compacted earth filling</dd></dl>`;
  }
  el.innerHTML = `<div class="details">${body}<div class="acts" style="margin-top:14px"><button class="btn small" id="m3Zoom">Zoom to it</button>${acts}</div></div>`;
  const $id = (s) => document.getElementById(s);
  $id("m3Zoom").onclick = () => zoomToItem(it);
  if ($id("m3W")) $id("m3W").onchange = () => { const b = +$id("m3W").value; $id("m3L").innerHTML = opts(colLong(b), Math.min(Math.max(+$id("m3L").value, b), 4 * b)); };
  if ($id("m3Set")) $id("m3Set").onclick = () => {
    if (it.kind === "column") { const b = +$id("m3W").value, l = +$id("m3L").value; edit3({ op: "size", key: o.key, section: $id("m3Ax").value === "x" ? [l, b] : [b, l] }, it.level); }
    else if (it.kind === "beam") edit3({ op: "size", key: o.key, section: [+$id("m3B").value, +$id("m3H").value] }, it.level);
    else if (it.kind === "slab") { const t = +$id("m3T").value; edit3({ op: "size", key: o.key, section: [t, t] }, it.level); }
  };
  if ($id("m3Del")) $id("m3Del").onclick = () => {
    const sel = M.sel; M.sel = null;
    if (sel.kind === "slab") edit3({ op: "delete", key: o.key, bays: o.bays }, sel.level);
    else edit3({ op: "delete", key: o.key }, sel.level);
  };
  if ($id("m3Wall")) $id("m3Wall").onchange = (e) => {
    const cur = new Set(M.data.no_wall || []);
    if (e.target.checked) cur.delete(o.key); else cur.add(o.key);
    decide({ key: "no_wall", choice: [...cur] });
  };
  if ($id("m3Scheme")) $id("m3Scheme").onchange = (e) => decide({ key: `stair:${o.key}`, choice: e.target.value });
  if ($id("m3Sys")) $id("m3Sys").onchange = (e) => decide({ key: "foundation", choice: e.target.value });
}

/* ------------------------------------------------------------------ events */

function bindUI() {
  const cv = M.renderer.domElement, tip = document.getElementById("m3dTip");
  cv.addEventListener("pointerdown", (ev) => { M.down = [ev.clientX, ev.clientY]; });
  cv.addEventListener("pointermove", (ev) => {
    if (ev.buttons) { tip.style.display = "none"; return; }
    let text = "";
    if (M.tool === "select") {
      const it = pickAt(ev);
      if (!sameItem(it, M.hover)) { M.hover = it; highlight(); }
      if (it) text = describe(it);
    } else {
      const t = showToolMarker(ev);
      text = t ? t.text : "";
    }
    if (text) {
      const r = cv.getBoundingClientRect();
      tip.textContent = text; tip.style.left = ev.clientX - r.left + 14 + "px"; tip.style.top = ev.clientY - r.top + 12 + "px"; tip.style.display = "block";
    } else tip.style.display = "none";
  });
  cv.addEventListener("pointerleave", () => { tip.style.display = "none"; if (M.hover) { M.hover = null; highlight(); } });
  cv.addEventListener("pointerup", (ev) => {
    if (!M.down || ev.button !== 0) return;
    const moved = Math.hypot(ev.clientX - M.down[0], ev.clientY - M.down[1]);
    M.down = null;
    if (moved > 4) return;
    if (M.tool === "select") { M.sel = pickAt(ev); highlight(); renderSide(); }
    else toolClick(ev);
  });
  cv.addEventListener("dblclick", (ev) => { const it = pickAt(ev); if (it) zoomToItem(it); });
  document.querySelectorAll("#m3dTools [data-tool]").forEach((b) => b.onclick = () => setTool3(b.dataset.tool));
  document.querySelectorAll("#m3dTools [data-view]").forEach((b) => b.onclick = () => view(b.dataset.view));
  document.getElementById("m3dShot").onclick = () => {
    M.renderer.render(M.scene, M.camera);
    const a = document.createElement("a");
    a.href = M.renderer.domElement.toDataURL("image/png");
    a.download = `${(S.snap && S.snap.file || "model").replace(/\.[^.]+$/, "")} 3D model.png`;
    a.click();
  };
  window.addEventListener("keydown", (e) => {
    if (S.step !== "model" || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) || e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key.toLowerCase();
    const tools = { v: "select", c: "column", b: "beam", s: "slab" };
    if (tools[k]) setTool3(tools[k]);
    if (k === "f") view("iso");
    if (k === "t") view("top");
    if (e.key === "Escape") { M.sel = null; highlight(); renderSide(); setTool3("select"); }
    if ((e.key === "Delete") && M.sel && ["column", "beam", "slab"].includes(M.sel.kind)) document.getElementById("m3Del") && document.getElementById("m3Del").click();
  });
  setTool3("select");
}

function describe(it) {
  const o = it.data;
  const lv = it.level >= 0 && M.data.levels[it.level] ? ` · ${M.data.levels[it.level].name}` : "";
  switch (it.kind) {
    case "column": return `${o.id} (${o.ref}) ${o.b} × ${o.h}${lv}`;
    case "beam": return `${o.id} ${o.from} to ${o.to}, ${o.w} × ${o.h}${lv}`;
    case "slab": return `${o.id}, ${o.t} mm slab${lv}`;
    case "wall": return `${o.t} mm blockwall`;
    case "stair": return `Stair ${o.name} at ${o.where}`;
    case "pad": return `${o.type} pad under ${o.ref}, ${o.B} × ${o.Ly} × ${o.h}`;
    case "combined": return `Combined footing ${o.name}`;
    case "strip": return `Strip ${o.type}, ${o.B} × ${o.h}`;
    case "gbeam": return `${o.kind === "strap" ? "Strap" : "Tie"} beam ${o.name}, ${o.w} × ${o.h}`;
    case "raft": return `Raft, ${o.h} mm`;
    case "cap": return `Pile cap ${o.name}, ${o.n} piles`;
    case "pile": return `Pile, ${o.d} mm`;
    case "groundslab": return "Ground floor slab, 150 mm";
    default: return it.kind;
  }
}
