/* Demo: the Oracle Agent takes the sample house from drawing to design, drawings and calculations (free demo mode).
   node record/agent-demo.mjs

   Studio runs from the sandbox with no API key, so only the free scripted demo can run, and with Oracle's own
   frame analysis (as on the hosted version). The long waits (design runs, calc sheets) are cut in the edit,
   with a marker saying how much time passed. */

import { Recorder } from "./recorder.mjs";

const rec = new Recorder("agent-demo", {
  drawing: "Sample - two-storey house (synthetic)",
  env: { ORACLE_ANALYSIS: "frame" },
});
const page = await rec.start();
// the home page's "Connect Claude" card is for live runs; this film is the free demo, so keep the screen clear
await page.addStyleTag({ content: "#connectCard { display: none !important; }" });
process.on("uncaughtException", (e) => { console.error(e); rec.server?.kill(); rec.browser?.close(); process.exit(1); });
process.on("unhandledRejection", (e) => { console.error(e); rec.server?.kill(); rec.browser?.close(); process.exit(1); });
const TIMEOUT = 6 * 60 * 1000;

// shown: not hidden and laid out (offsetParent is null for fixed boxes such as dialogs, so use the size)
const visible = (sel) => page.waitForFunction((s) => { const e = document.querySelector(s); if (!e || e.hidden) return false;
  const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; }, sel, { timeout: TIMEOUT });
const asking = () => page.waitForFunction(() => {
  const a = document.querySelector("#agAsk");
  return a && !a.hidden && document.querySelector("#agOptions .ag-opt");
}, null, { timeout: TIMEOUT });
const finished = () => page.waitForFunction(() => { const d = document.querySelector("#agDone"); return d && !d.hidden; }, null, { timeout: TIMEOUT });
// the n-th finished step whose result mentions `text` (e.g. "beams and" for a design run)
const results = (text, n = 1) => page.waitForFunction(([t, k]) => [...document.querySelectorAll("#agTimeline .ev.tool.done .res")]
  .filter((r) => r.textContent.toLowerCase().includes(t)).length >= k, [text, n], { timeout: TIMEOUT });
// a slice of the side panel, top to bottom in page pixels (the whole panel is too tall to zoom on)
const side = async (top, height) => {
  const r = await page.evaluate(() => { const b = document.querySelector("#sideTabs").closest(".side").getBoundingClientRect(); return { x: b.x, w: b.width, y: b.y, h: b.height }; });
  const y = top === "bottom" ? r.y + r.h - height : r.y + top;
  return { x: r.x - 10, y: y - 10, w: r.w + 20, h: height + 20 };
};
const span = async (a, b, pad = 18) => {
  const [p, q] = [await page.locator(a).first().boundingBox(), await page.locator(b).first().boundingBox()];
  const x = Math.min(p.x, q.x), y = Math.min(p.y, q.y);
  return { x: x - pad, y: y - pad, w: Math.max(p.x + p.width, q.x + q.width) - x + 2 * pad, h: Math.max(p.y + p.height, q.y + q.height) - y + 2 * pad };
};

// Home: the sample drawing in the list.
await page.waitForFunction(() => typeof S !== "undefined" && document.querySelector("#recentList .recent-item"), null, { timeout: 60000 });
await page.waitForTimeout(1200);

await rec.capture();
await rec.hold(0.6);

await rec.line("intro", async () => {
  rec.camera(null);
  const b = await page.locator("#recentList .recent-item").first().boundingBox();
  await rec.moveTo(b.x + b.width * 0.35, b.y + b.height / 2, 1.4);
});

await rec.line("open", async () => {
  await rec.clickOn("#recentList .recent-item", 0.5);
  await visible("#codeChoice");
  await page.waitForTimeout(400);
  rec.camera(await rec.box("#codeChoice .card, #codeChoice > div", 20));
  await rec.atWord("open", "code");
  const b = await page.locator('#codeOptions [data-code="bs8110"]').boundingBox();
  await rec.moveTo(b.x + b.width / 2, b.y + b.height / 2, 0.8);
  await rec.atWord("open", "eightyone");
  await rec.click();
  await page.waitForFunction(() => S.snap && S.snap.design_code && S.step === "plans", null, { timeout: 60000 });
  rec.camera(null);
});

await rec.line("handover", async () => {
  await rec.atWord("handover", "general");
  await rec.clickOn('#steps [data-step="ga"]', 0.8);
  await visible("#agentOwnBtn");
  await page.waitForTimeout(300);
  rec.camera(await rec.box("#gaEmpty .empty-card", 30));
  await rec.atWord("handover", "agent");
  await rec.clickOn("#agentOwnBtn", 0.7);
  await visible("#agSetup");
});

await rec.line("brief", async () => {
  rec.camera(await span("#agBrief", "#agGo", 40), { cap: "left" });
  await rec.clickOn("#agBrief", 0.6);
  await rec.type("Two-storey house, residential loads. ", 55);
  await rec.clickOn('#agChips [data-add^="Allowable"]', 0.5);
  await rec.atWord("brief", "check");
  const b = await page.locator('#agAutonomy [data-v="ask"]').boundingBox();
  await rec.moveTo(b.x + b.width / 2, b.y + b.height / 2, 0.6);
});

await rec.line("demo", async () => {
  await rec.atWord("demo", "free");
  await rec.clickOn('#agMode [data-v="demo"]', 0.6);
  await rec.atWord("demo", "engineering");
  const b = await page.locator("#agGo").boundingBox();
  await rec.moveTo(b.x + b.width / 2, b.y + b.height / 2, 0.7);
}, 0.2);

await rec.click();                               // Start the agent
await visible("#agRun");

await rec.line("layout", async () => {
  rec.camera(null);
  await rec.moveTo(1500, 980, 1.0);
  await rec.atWord("layout", "checks");
  rec.camera(await side(110, 520), { cap: "left" });
});

await rec.cut(asking, "the agent lays out and checks the GA");

await rec.line("look", async () => {
  rec.camera(await rec.box("#canvasWrap", 0));
  await rec.atWord("look", "approve");
  rec.camera(await rec.box("#agAsk", 16), { cap: "left" });
});

await rec.line("approve", async () => {
  await rec.clickOn('#agOptions .ag-opt[data-k="0"]', 0.9);
});

await rec.line("design", async () => {
  rec.camera(await side("bottom", 520), { cap: "left" });
  await rec.moveTo(1500, 980, 1.0);              // out of the way
});

await rec.cut(asking, "analysis and design");

await rec.line("stair", async () => {
  rec.camera(await rec.box("#agAsk", 16), { cap: "left" });
  const b = await page.locator('#agOptions .ag-opt[data-k="0"]').boundingBox();
  await rec.atWord("stair", "asks");
  await rec.moveTo(b.x + b.width / 2, b.y + b.height / 2, 0.9);
});

await rec.line("across", async () => {
  await rec.click();
  await rec.hold(0.5);
  await rec.moveTo(1500, 980, 1.0);
});

await rec.cut(() => results("beams and", 2), "the design runs again");

await rec.line("outputs", async () => {
  rec.camera(await side("bottom", 520), { cap: "left" });
});

await rec.cut(async () => {
  await finished();
  // draw the beam details sheet now, so it is ready when the film opens it (the first view of a sheet is slow)
  await page.evaluate(async () => {
    const d = await (await fetch("/api/details")).json();
    const m = (d.manifest || d).drawings || [];
    const beams = m.find((x) => String(x.number).startsWith("S-201")) || m[0];
    if (beams) await fetch(`/api/details/sheet/${beams.key}/1`);
    await fetch("/api/rebar3d");                 // and the bars for the 3D model
  }).catch(() => {});
}, "detail drawings and calculation sheets");

await rec.line("report", async () => {
  await page.evaluate(() => document.querySelector("#agTimeline .ev.report")?.scrollIntoView({ block: "start", behavior: "smooth" }));
  rec.camera(await side(110, 560), { cap: "left" });
  await rec.atWord("report", "decision");
  await page.evaluate(() => { const p = document.querySelector("#agTimeline").closest(".tab-body"); p.scrollBy({ top: 320, behavior: "smooth" }); });
  await rec.atWord("report", "engineer");
  await page.evaluate(() => { const p = document.querySelector("#agTimeline").closest(".tab-body"); p.scrollBy({ top: 420, behavior: "smooth" }); });
});

await rec.line("studio", async () => {
  rec.camera(null);
  await rec.clickOn('#steps [data-step="design"]', 0.8);
  await rec.atWord("studio", "detail");
  await rec.clickOn('#steps [data-step="details"]', 0.6);
  await page.waitForSelector('.dt-card[data-key]', { timeout: 60000 });
  const beams = page.locator(".dt-card[data-key]", { hasText: "S-201" });
  await rec.click(...await beams.boundingBox().then((b) => [b.x + b.width / 2, b.y + b.height / 2]), 0.6);
  await page.waitForFunction(() => { const i = document.querySelector("#dtImg"); return i && !i.hidden && i.naturalWidth; }, null, { timeout: 120000 }).catch(() => {});
  await page.evaluate(() => document.querySelector(".dt-viewer").scrollIntoView({ block: "start", behavior: "smooth" }));
  await rec.moveTo(1800, 1000, 0.6);
  await rec.hold(0.4);
  const v = await page.locator("#dtImg").boundingBox();          // the beam elevations, top left of the sheet
  rec.camera({ x: v.x, y: v.y, w: v.width * 0.6, h: v.height * 0.5 });
}, 2.6);

await rec.line("rebar", async () => {
  rec.camera(null);
  await rec.clickOn('#steps [data-step="model"]', 0.7);
  await page.waitForSelector("#m3Bars", { timeout: 60000 });
  await page.evaluate(() => document.querySelector("#m3Bars").scrollIntoView({ block: "center" }));
  await rec.hold(0.3);
  await rec.clickOn("#m3Bars", 0.8);                       // Show the bars of the detail drawings
  await page.waitForSelector("#m3Ghost", { timeout: 120000 });
  await page.waitForFunction(() => document.getElementById("m3dLoading").hidden, null, { timeout: 120000 });
  const c = await page.locator("#m3dCanvas").boundingBox();
  rec.camera({ x: c.x + c.width * 0.26, y: c.y + c.height * 0.2, w: c.width * 0.48, h: c.height * 0.56 });
  // turn the model slowly: drag across the canvas
  await rec.moveTo(c.x + c.width * 0.42, c.y + c.height * 0.55, 0.8);
  await page.mouse.down();
  await rec.moveTo(c.x + c.width * 0.62, c.y + c.height * 0.52, 3.2);
  await page.mouse.up();
  // rest on empty background inside the canvas, so no bar stays lit up under the pointer
  await rec.moveTo(c.x + c.width * 0.9, c.y + c.height * 0.1, 0.9);
  await rec.moveTo(c.x + c.width * 0.92, c.y + c.height * 0.08, 0.3);
}, 0.6);

await rec.line("outro", async () => {}, 2.0);   // stay on the bars to the end

await rec.finish();
