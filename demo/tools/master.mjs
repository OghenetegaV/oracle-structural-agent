/* Render a demo and master it for publishing.

   1. Remotion renders out/<id>-raw.mp4 (1080p60).
   2. Two-pass loudness normalisation to -16 LUFS integrated, -1.5 dBTP true peak (the usual web/social target).
   3. Video re-encoded to standard BT.709 limited range (Remotion's JPEG frames come out full range, which some
      players show washed out), H.264 High, CRF 16, +faststart for instant playback on the web.
   Also writes out/<id>.srt (captions from the narration timings) for players and YouTube.

   node tools/master.mjs rename-grid */

import ffmpegPath from "ffmpeg-static";
import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DEMO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const id = process.argv[2];
if (!id) throw new Error("Which demo? e.g. node tools/master.mjs rename-grid");
const out = (f) => path.join(DEMO, "out", f);
const pub = (f) => JSON.parse(fs.readFileSync(path.join(DEMO, "public", id, f), "utf8"));

// no shell: the path has spaces ("FrontEnd Dev"), which a shell would split into separate arguments
const cli = path.join(DEMO, "node_modules", "@remotion", "cli", "remotion-cli.js");
execFileSync(process.execPath, [cli, "render", "src/index.ts", id, out(`${id}-raw.mp4`), "--log=error"], { cwd: DEMO, stdio: "inherit" });

// Loudness: one fixed gain to -16 LUFS, then a true-peak limiter for the few peaks it pushes past -1.5 dBTP.
// (ffmpeg's loudnorm silently turns dynamic when linear gain would overshoot the peak ceiling, and dynamic
// mode lifts the music between lines up to the voice, flattening the mix.)
const probe = spawnSync(ffmpegPath, ["-hide_banner", "-i", out(`${id}-raw.mp4`), "-vn", "-af", "ebur128", "-f", "null", "-"], { encoding: "utf8" });
const integrated = parseFloat(probe.stderr.match(/Summary:[\s\S]*?I:\s+(-?[\d.]+) LUFS/)[1]);
const gain = -16 - integrated;
const m = { input_i: integrated };
const norm = `volume=${gain.toFixed(2)}dB,aresample=192000,alimiter=limit=0.84:attack=1:release=60:level=false,aresample=48000`;
execFileSync(ffmpegPath, ["-hide_banner", "-loglevel", "error", "-y", "-i", out(`${id}-raw.mp4`),
  "-vf", "scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuv420p",
  "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
  "-c:v", "libx264", "-profile:v", "high", "-preset", "slow", "-crf", "16", "-r", "60",
  "-af", norm, "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", out(`${id}.mp4`)], { stdio: "inherit" });

// captions: one cue per narration line, at its place in the video
const { SCREEN_IN } = { SCREEN_IN: 2.75 };          // keep in step with src/theme.ts
const timeline = pub("timeline.json"), voice = pub("voice.json"), script = pub("script.json");
const ts = (s) => new Date(Math.max(0, s) * 1000).toISOString().slice(11, 23).replace(".", ",");
const cues = timeline.events.filter((e) => e.name === "line").map((e, k) => {
  const text = script.lines.find((l) => l.id === e.id).text;
  return `${k + 1}\n${ts(SCREEN_IN + e.t)} --> ${ts(SCREEN_IN + e.t + voice[e.id].duration + 0.3)}\n${text}\n`;
});
fs.writeFileSync(out(`${id}.srt`), cues.join("\n"), "utf8");
console.log(`Mastered out/${id}.mp4 (measured ${m.input_i} LUFS -> -16) and out/${id}.srt`);
