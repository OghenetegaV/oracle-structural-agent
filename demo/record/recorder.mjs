/* Records one scripted demo of Oracle Studio.

   - Runs Studio from demo/sandbox (a copy, reset before every take), so the real projects are never touched.
   - Drives Edge with Playwright at 1920x1080 and device scale 2, and captures every repaint as a 3840x2160
     frame over the DevTools screencast, so zooms in the edit stay sharp.
   - Draws a smooth cursor with click ripples into the page (browser captures don't show the mouse).
   - Paces each step to its narration line (public/<id>/voice.json) and logs when everything happened:
     out/<id>/timeline.json drives the camera, captions and audio in the edit (src/).
   - Assembles the frames into out/<id>/screen.mp4 at a constant 60 fps (public/<id>/screen.mp4 for Remotion). */

import { chromium } from "playwright-core";
import ffmpegPath from "ffmpeg-static";
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DEMO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const ROOT = path.resolve(DEMO, "..");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const now = () => performance.timeOrigin / 1000 + performance.now() / 1000;
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

const CURSOR = () => {
  const make = () => {
    if (document.getElementById("demo-cursor")) return;
    const st = document.createElement("style");
    st.textContent = `
      #demo-cursor { position: fixed; left: 0; top: 0; z-index: 2147483647; pointer-events: none; will-change: transform;
        filter: drop-shadow(0 2px 3px rgba(0,0,0,.35)); transition: opacity .3s; }
      .demo-ripple { position: fixed; z-index: 2147483646; pointer-events: none; width: 44px; height: 44px; margin: -22px 0 0 -22px;
        border-radius: 50%; border: 3px solid #2f8bff; background: rgba(47,139,255,.18); animation: demo-ripple .55s ease-out forwards; }
      @keyframes demo-ripple { from { transform: scale(.25); opacity: 1; } to { transform: scale(1.35); opacity: 0; } }
      * { cursor: none !important; }`;
    document.head.appendChild(st);
    const c = document.createElement("div");
    c.id = "demo-cursor";
    c.innerHTML = `<svg width="30" height="30" viewBox="0 0 24 24"><path d="M4 2.5 4 19.6l4.7-4.4 3 6.6 3-1.4-3-6.4 6.6-.3z"
      fill="#fff" stroke="#111" stroke-width="1.3" stroke-linejoin="round"/></svg>`;
    c.style.transform = "translate(-100px,-100px)";
    document.body.appendChild(c);
    const move = (e) => { c.style.transform = `translate(${e.clientX - 4}px,${e.clientY - 2}px)`; };
    window.addEventListener("pointermove", move, true);
    window.addEventListener("pointerdown", (e) => {
      move(e);
      const r = document.createElement("div");
      r.className = "demo-ripple";
      r.style.left = e.clientX + "px"; r.style.top = e.clientY + "px";
      document.body.appendChild(r);
      setTimeout(() => r.remove(), 700);
    }, true);
  };
  if (document.body) make(); else document.addEventListener("DOMContentLoaded", make);
};

export class Recorder {
  /* drawing: the drawing (and its project) to copy into the sandbox; env: extra settings for Studio. */
  constructor(id, { port = 8791, drawing = null, env = {} } = {}) {
    this.id = id;
    this.port = port;
    this.drawing = drawing;
    this.env = env;
    this.cuts = [];
    this.out = path.join(DEMO, "out", id);
    this.frames = path.join(this.out, "frames");
    this.voice = JSON.parse(fs.readFileSync(path.join(DEMO, "public", id, "voice.json"), "utf8"));
    this.events = [];
    this.frameLog = [];
    this.mouse = [1500, 700];
  }

  /* Reset the sandbox, start Studio from it, open Edge on it. */
  async start() {
    fs.rmSync(this.out, { recursive: true, force: true });
    fs.mkdirSync(this.frames, { recursive: true });
    execFileSync("python", [path.join(DEMO, "tools", "make_sandbox.py"), ...(this.drawing ? [this.drawing] : [])], { stdio: "inherit" });
    this.server = spawn("python", ["-m", "oracle.studio", "--no-browser", "--port", String(this.port)],
      { cwd: path.join(DEMO, "sandbox"), stdio: "ignore", windowsHide: true,
        env: { ...process.env, ANTHROPIC_API_KEY: "", PYTHONIOENCODING: "utf-8", ...this.env } });
    for (let i = 0; i < 60; i++) {
      try { if ((await fetch(`${this.url}api/status`)).ok) break; } catch { /* not up yet */ }
      await sleep(500);
    }
    this.browser = await chromium.launch({ channel: "msedge" });
    this.page = await this.browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 2 });
    await this.page.addInitScript(() => { try { localStorage.setItem("oracleStudio.tourSeen.v2", "1"); } catch { /* fine */ } });
    await this.page.addInitScript(CURSOR);
    await this.page.goto(this.url);
    return this.page;
  }

  get url() { return `http://127.0.0.1:${this.port}/`; }

  /* Begin capturing frames; t = 0 of the timeline. */
  async capture() {
    this.cdp = await this.page.context().newCDPSession(this.page);
    let n = 0;
    this.cdp.on("Page.screencastFrame", async (f) => {
      const file = `f${String(++n).padStart(6, "0")}.jpg`;
      fs.writeFileSync(path.join(this.frames, file), Buffer.from(f.data, "base64"));
      this.frameLog.push([f.metadata.timestamp, file]);
      try { await this.cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }); } catch { /* stopped */ }
    });
    await this.page.mouse.move(...this.mouse);
    this.t0 = now();
    await this.cdp.send("Page.startScreencast", { format: "jpeg", quality: 92, maxWidth: 3840, maxHeight: 2160, everyNthFrame: 1 });
    await this.nudge();
  }

  /* A tiny repaint, so a still screen still yields a frame right now. */
  async nudge() { await this.page.evaluate(() => { const c = document.getElementById("demo-cursor"); if (c) c.style.opacity = c.style.opacity === "0.999" ? "1" : "0.999"; }); }

  t() { return now() - this.t0; }

  mark(name, data = {}) { this.events.push({ t: +this.t().toFixed(3), name, ...data }); }

  /* Point the camera at a box in page pixels ({x, y, w, h}), or the whole screen with no box. */
  camera(box, opts = {}) { this.mark("camera", { box: box || null, ...opts }); }

  async box(selector, pad = 24) {
    const b = await this.page.locator(selector).first().boundingBox();
    return { x: b.x - pad, y: b.y - pad, w: b.width + 2 * pad, h: b.height + 2 * pad };
  }

  /* Speak one narration line while `actions` run; the step lasts at least the line plus `gap` seconds. */
  async line(id, actions, gap = 0.45) {
    const start = this.t();
    this.mark("line", { id, duration: this.voice[id].duration });
    await actions?.();
    const left = start + this.voice[id].duration + gap - this.t();
    if (left > 0) await this.hold(left);
  }

  /* Wait until the narration reaches a word of the current line (its first occurrence at or after `nth`). */
  async atWord(id, word, nth = 0) {
    const line = [...this.events].reverse().find((e) => e.name === "line" && e.id === id);
    const hits = this.voice[id].words.filter((w) => w[2].toLowerCase().replace(/[^a-z0-9']/g, "") === word.toLowerCase());
    if (!hits.length) throw new Error(`No word "${word}" in line ${id}`);
    const left = line.t + hits[Math.min(nth, hits.length - 1)][0] - this.t();
    if (left > 0) await this.hold(left);
  }

  async hold(seconds) {
    const end = this.t() + seconds;
    while (this.t() < end) { await sleep(Math.min(250, (end - this.t()) * 1000)); await this.nudge(); }
  }

  /* Glide the cursor to (x, y) along a gentle arc, easing in and out. */
  async moveTo(x, y, dur = 0.7) {
    const [x0, y0] = this.mouse;
    const dist = Math.hypot(x - x0, y - y0);
    const bend = Math.min(80, dist * 0.12);
    const nx = -(y - y0) / (dist || 1), ny = (x - x0) / (dist || 1);
    const t0 = this.t();
    for (;;) {
      const k = Math.min(1, (this.t() - t0) / dur), e = ease(k), arc = Math.sin(Math.PI * e) * bend;
      await this.page.mouse.move(x0 + (x - x0) * e + nx * arc, y0 + (y - y0) * e + ny * arc);
      if (k >= 1) break;
      await sleep(8);
    }
    this.mouse = [x, y];
  }

  async click(x, y, dur) {
    if (x !== undefined) await this.moveTo(x, y, dur);
    await sleep(120);
    await this.page.mouse.down();
    await sleep(90);
    await this.page.mouse.up();
    this.mark("click", { x: this.mouse[0], y: this.mouse[1] });
  }

  async clickOn(selector, dur) {
    const b = await this.page.locator(selector).first().boundingBox();
    await this.click(b.x + b.width / 2, b.y + b.height / 2, dur);
  }

  async type(text, delay = 120) {
    for (const ch of text) { await this.page.keyboard.type(ch); await sleep(delay + Math.random() * 50); }
  }

  /* Cut a wait out of the video: `wait` runs while the recording carries on, and the edit jumps from its start to
     its end, showing how much time passed. No narration may fall inside a cut. */
  async cut(wait, label = "later") {
    await this.hold(0.25);
    const a = this.t();
    await wait();
    await this.hold(0.35);
    const b = this.t();
    this.cuts.push([a, b]);
    if (b - a >= 3) this.events.push({ t: +a.toFixed(3), name: "skip", seconds: +(b - a).toFixed(1), label });   // a blink needs no marker
  }

  async key(k, label) { this.mark("key", { label: label || k }); await this.page.keyboard.press(k); }

  /* Stop capturing, close everything, and build screen.mp4 + timeline.json. */
  async finish() {
    await this.hold(0.3);
    const end = this.t();
    await this.cdp.send("Page.stopScreencast");
    await sleep(300);
    await this.browser.close();
    this.server.kill();
    // take the cuts out: frames inside one are dropped (bar the one on screen at its end, which shows at its
    // start), and every later frame and event moves earlier by the time cut
    const cutBefore = (t) => this.cuts.reduce((s, [a, b]) => s + Math.max(0, Math.min(t, b) - a), 0);
    let frames = this.frameLog.map(([ts, f]) => [ts - this.t0, f]).sort((a, b) => a[0] - b[0]);
    for (const [a, b] of this.cuts) {
      const atEnd = [...frames].reverse().find(([t]) => t <= b);
      frames = frames.filter(([t]) => t <= a || t >= b);
      if (atEnd && atEnd[0] > a) frames.push([b, atEnd[1]]);
      frames.sort((x, y) => x[0] - y[0]);
    }
    frames = frames.map(([t, f]) => [t - cutBefore(t) + this.t0, f]);
    for (const e of this.events) e.t = +(e.t - cutBefore(e.t)).toFixed(3);      // a skip sits at its own cut's start
    const cutTotal = cutBefore(end);
    const lines = [];
    for (let i = 0; i < frames.length; i++) {
      const t = Math.max(0, frames[i][0] - this.t0), next = i + 1 < frames.length ? frames[i + 1][0] - this.t0 : end - cutTotal;
      if (i === 0 && t > 0) lines.push(`file 'frames/${frames[0][1]}'`, `duration ${t.toFixed(4)}`);
      lines.push(`file 'frames/${frames[i][1]}'`, `duration ${Math.max(0.001, next - t).toFixed(4)}`);
    }
    lines.push(`file 'frames/${frames.at(-1)[1]}'`);
    fs.writeFileSync(path.join(this.out, "frames.txt"), lines.join("\n"));
    const mp4 = path.join(this.out, "screen.mp4");
    execFileSync(ffmpegPath, ["-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "frames.txt",
      "-vf", "fps=60,format=yuv420p", "-c:v", "libx264", "-preset", "slow", "-crf", "14", "-movflags", "+faststart", mp4],
      { cwd: this.out, stdio: "inherit" });
    const pub = path.join(DEMO, "public", this.id);
    fs.copyFileSync(mp4, path.join(pub, "screen.mp4"));
    const timeline = { id: this.id, duration: +(end - cutTotal).toFixed(3), cut: +cutTotal.toFixed(1), size: [1920, 1080], frames: frames.length, events: this.events };
    fs.writeFileSync(path.join(pub, "timeline.json"), JSON.stringify(timeline, null, 1));
    console.log(`${this.id}: ${(end - cutTotal).toFixed(1)} s (${cutTotal.toFixed(0)} s cut), ${frames.length} frames -> public/${this.id}/screen.mp4`);
  }
}

export { sleep };
