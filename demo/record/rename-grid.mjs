/* Demo: rename a grid line (Da -> C', matching the drawing's own A', B'). node record/rename-grid.mjs */

import { Recorder } from "./recorder.mjs";

const rec = new Recorder("rename-grid");
const page = await rec.start();

// Into the GA step of the demo project, First floor, Select tool.
await page.waitForFunction(() => typeof S !== "undefined" && (S.step === "ga" || document.querySelector(".recent-item")?.offsetParent), null, { timeout: 60000 });
if (await page.evaluate(() => S.step !== "ga")) await page.click(".recent-item");
await page.waitForFunction(() => S.step === "ga" && grid(), null, { timeout: 60000 });
await page.waitForTimeout(1500);

// Where things are on screen (page pixels).
const at = await page.evaluate(() => {
  const g = grid(), r = document.querySelector("#canvas").getBoundingClientRect(), f = gridFrame();
  const y = (lab) => r.top + toScreen(0, g.h.find((a) => a.label === lab).pos)[1];
  const x = (lab) => r.left + toScreen(g.v.find((a) => a.label === lab).pos, 0)[0];
  const bubbleL = r.left + toScreen(f.x0 - f.m * 0.72, 0)[0], bubbleR = r.left + toScreen(f.x1 + f.m * 0.72, 0)[0];
  return { yA: y("A"), yB2: y("B'"), yC: y("C"), yDa: y("Da"), yD: y("D"), yF: y("F"), x8: x("8"), x7: x("7"), bubbleL, bubbleR };
});
// the bubble centre is a little beyond the line's end; find it from the drawn circle nearest the line end
const bubble = await page.evaluate(({ yDa, bubbleL, bubbleR }) => {
  const near = (bx) => [...document.querySelectorAll("#canvas circle")].map((c) => c.getBoundingClientRect())
    .filter((b) => b.width > 12 && b.width < 60 && Math.abs(b.top + b.height / 2 - yDa) < 8)
    .sort((a, b) => Math.abs(a.left - bx) - Math.abs(b.left - bx))[0];
  const L = near(bubbleL), R = near(bubbleR);
  return { L: [L.left + L.width / 2, L.top + L.height / 2], R: [R.left + R.width / 2, R.top + R.height / 2] };
}, at);

await rec.capture();
await rec.hold(0.6);

await rec.line("intro", async () => {
  rec.camera(null);
  await rec.atWord("intro", "prime");
  rec.camera({ x: bubble.L[0] - 60, y: at.yA - 70, w: 640, h: at.yD - at.yA + 140 });
  await rec.moveTo(bubble.L[0] + 120, at.yA + 4, 0.9);
  await rec.moveTo(bubble.L[0] + 120, at.yB2 + 4, 0.8);
  await rec.atWord("intro", "added");
  await rec.moveTo(bubble.L[0] + 46, bubble.L[1] + 4, 0.8);
});

await rec.line("tool", async () => {
  rec.camera(await rec.box("#toolbar", 40));
  const g = await page.locator('#toolbar [data-tool="grid"]').boundingBox();
  await rec.moveTo(g.x + g.width / 2, g.y + g.height / 2 + 6, 0.9);
  await rec.atWord("tool", "g");
  await rec.key("g", "G");
});

await rec.line("hover", async () => {
  rec.camera({ x: bubble.L[0] - 60, y: at.yC - 160, w: 760, h: 380 });
  await rec.moveTo(bubble.L[0] + 260, at.yDa + 1, 1.0);   // on the line: it lights up, with its tip
  await rec.hold(0.9);
  await rec.atWord("hover", "click");
  await rec.click(bubble.L[0], bubble.L[1], 0.6);          // the bubble
});

await rec.line("type", async () => {
  rec.camera(await rec.box("#gridPop", 70));
  await rec.hold(0.6);
  await rec.type("C'");
  await rec.atWord("type", "enter");
  await rec.key("Enter", "Enter ↵");
  await page.waitForTimeout(250);
  await rec.moveTo(rec.mouse[0] + 3, rec.mouse[1] + 2, 0.15);   // refresh the tip: "Grid line C'", not the old name
});

await rec.line("follow", async () => {
  rec.camera({ x: bubble.L[0] - 60, y: at.yC - 140, w: 560, h: 330 });
  await rec.moveTo(1700, 640, 1.0);                         // off the drawing: no crosshair or tip in the shot
  await rec.atWord("follow", "ends");
  rec.camera(null);
  await rec.atWord("follow", "every");
  rec.camera({ x: bubble.R[0] - 520, y: at.yC - 140, w: 600, h: 330 });
});

await rec.line("outro", async () => {
  rec.camera(await rec.box("#undoBtn", 150));
  await rec.atWord("outro", "undo");
  await rec.clickOn("#undoBtn", 0.8);
  await rec.hold(0.7);
  rec.camera({ x: bubble.L[0] - 60, y: at.yC - 140, w: 560, h: 330 });
}, 1.2);

await rec.finish();
