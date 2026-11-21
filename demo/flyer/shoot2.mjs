// Flyer screenshots from the sandbox Studio on port 8792: a tight GA crop and a clean 3D model shot.
import { chromium } from "playwright-core";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const b = await chromium.launch({ channel: "msedge" });
const p = await b.newPage({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2.5 });
await p.addInitScript(() => { try { localStorage.setItem("oracleStudio.tourSeen.v2", "1"); } catch { /* fine */ } });
await p.goto("http://127.0.0.1:8792/");
await p.waitForFunction(() => typeof S !== "undefined" && S.step === "ga" && grid(), null, { timeout: 60000 });
await p.locator("label", { hasText: "Check markers" }).click();   // no red "!" on a flyer
await sleep(7000);                                                     // the tool hint fades after 6 s
const c = await p.locator("#canvas").boundingBox();
await p.screenshot({ path: "flyer/shots/ga-crop.png", clip: { x: c.x + 30, y: c.y + 160, width: c.width - 60, height: c.height - 210 } });

await p.evaluate(() => setStep("model"));
await sleep(6000);
await p.click("#m3dImmersive");
await sleep(2500);
// the model area, below the app header and the 3D toolbar
const shot = async (file) => p.screenshot({ path: file, clip: { x: 0, y: 125, width: 1600, height: 875 } });
await shot("flyer/shots/model-light.png");
await p.click("#themeBtn");
await sleep(2500);
await shot("flyer/shots/model-dark.png");
await p.click("#themeBtn");                    // leave the theme as it was
await b.close();
