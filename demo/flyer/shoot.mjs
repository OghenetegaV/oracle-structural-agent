import { chromium } from "playwright-core";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
for (let i = 0; i < 40; i++) { try { if ((await fetch("http://127.0.0.1:8792/api/status")).ok) break; } catch {} await sleep(500); }
const b = await chromium.launch({ channel: "msedge" });
const p = await b.newPage({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2 });
await p.addInitScript(() => { try { localStorage.setItem("oracleStudio.tourSeen.v2", "1"); } catch {} });
await p.goto("http://127.0.0.1:8792/");
await p.waitForFunction(() => typeof S !== "undefined" && (S.step === "ga" || document.querySelector(".recent-item")?.offsetParent), null, { timeout: 60000 });
if (await p.evaluate(() => S.step !== "ga")) await p.click(".recent-item");
await p.waitForFunction(() => S.step === "ga" && grid(), null, { timeout: 60000 });
await sleep(2000);
await p.screenshot({ path: "flyer/shots/ga.png" });
console.log(await p.evaluate(() => [...document.querySelectorAll("#steps [data-step]")].map(b => b.dataset.step + (b.disabled ? "(off)" : ""))));
await p.evaluate(() => setStep("model"));
await sleep(8000);
await p.screenshot({ path: "flyer/shots/model.png" });
await b.close();
