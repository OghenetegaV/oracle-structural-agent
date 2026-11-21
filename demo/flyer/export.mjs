// Export the flyer: a print-ready A4 PDF and a 300 dpi PNG (for WhatsApp, LinkedIn and email).
//   node flyer/export.mjs
import { chromium } from "playwright-core";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const url = pathToFileURL(path.join(here, "flyer.html")).href;
const b = await chromium.launch({ channel: "msedge" });

const pdf = await b.newPage();
await pdf.goto(url, { waitUntil: "networkidle" });
await pdf.pdf({ path: path.join(here, "Oracle-Studio-launch-flyer.pdf"), format: "A4", printBackground: true, margin: { top: 0, right: 0, bottom: 0, left: 0 } });

// A4 at 96 px/in is 794 x 1123; 3.125x gives 2481 x 3509 px, i.e. 300 dpi
const png = await b.newPage({ viewport: { width: 794, height: 1123 }, deviceScaleFactor: 3.125 });
await png.goto(url, { waitUntil: "networkidle" });
await png.screenshot({ path: path.join(here, "Oracle-Studio-launch-flyer.png"), clip: { x: 0, y: 0, width: 794, height: 1123 } });

await b.close();
console.log("Wrote Oracle-Studio-launch-flyer.pdf and .png");
