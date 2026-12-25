import { AbsoluteFill, Audio, Easing, Img, interpolate, OffthreadVideo, Sequence, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { BLUE, BLUE_SOFT, END, FONT, FPS, INK, NAVY, NAVY_2, SCREEN_IN, TITLE } from "./theme";

type Box = { x: number; y: number; w: number; h: number };
type Ev = { t: number; name: string; id?: string; duration?: number; box?: Box | null; label?: string; seconds?: number; cap?: "left" };
type Timeline = { duration: number; events: Ev[] };
type Voice = Record<string, { duration: number; words: [number, number, string][] }>;
type Script = { title: string; kicker: string; tag?: string; tagline?: string; lines: { id: string; text: string }[] };
export type DemoProps = { id: string; timeline: Timeline; voice: Voice; script: Script };

export const demoLength = (tl: Timeline) => SCREEN_IN + tl.duration + END - 0.4;

// ---------------------------------------------------------------- camera

const W = 1920, H = 1080, FULL = 0.86, MAX = 2.0, MOVE = 1.05;
const LIFT = 70;            // zoomed shots sit this much higher (screen px), clear of the captions
type Cam = { s: number; cx: number; cy: number };
const FULL_CAM: Cam = { s: FULL, cx: W / 2, cy: H / 2 };
const smooth = Easing.bezier(0.65, 0, 0.35, 1);

const target = (box?: Box | null): Cam => {
  if (!box) return FULL_CAM;
  const s = Math.min(MAX, Math.max(FULL, Math.min((W * 0.8) / box.w, (H * 0.68) / box.h)));
  const hw = W / 2 / s, hh = H / 2 / s;
  const clamp = (v: number, lo: number, hi: number) => (lo > hi ? (lo + hi) / 2 : Math.min(hi, Math.max(lo, v)));
  return { s, cx: clamp(box.x + box.w / 2, hw, W - hw), cy: clamp(box.y + box.h / 2 + LIFT / s, hh, H - hh) };
};

const mix = (a: Cam, b: Cam, k: number): Cam => ({
  s: Math.exp(Math.log(a.s) + (Math.log(b.s) - Math.log(a.s)) * k),
  cx: a.cx + (b.cx - a.cx) * k,
  cy: a.cy + (b.cy - a.cy) * k,
});

const cameraAt = (events: Ev[], t: number): Cam => {
  let cam = FULL_CAM;
  const moves = events.filter((e) => e.name === "camera");
  for (let i = 0; i < moves.length && moves[i].t <= t; i++) {
    const from = cam, to = target(moves[i].box);
    const end = i + 1 < moves.length ? Math.min(t, moves[i + 1].t) : t;
    cam = mix(from, to, smooth(Math.min(1, (end - moves[i].t) / MOVE)));
  }
  return cam;
};

// ---------------------------------------------------------------- pieces

const Backdrop: React.FC = () => {
  const f = useCurrentFrame();
  const drift = Math.sin(f / FPS / 6) * 40;
  return (
    <AbsoluteFill style={{ background: `radial-gradient(1200px 800px at ${50 + drift / 20}% 35%, ${NAVY_2} 0%, ${NAVY} 70%)` }}>
      <AbsoluteFill style={{
        backgroundImage: `linear-gradient(rgba(143,192,255,.05) 1px, transparent 1px), linear-gradient(90deg, rgba(143,192,255,.05) 1px, transparent 1px)`,
        backgroundSize: "64px 64px", backgroundPosition: `${drift}px ${drift / 2}px`,
        maskImage: "radial-gradient(circle at 50% 45%, black 20%, transparent 75%)",
      }} />
    </AbsoluteFill>
  );
};

const Screen: React.FC<{ id: string; events: Ev[]; t: number; appear: number }> = ({ id, events, t, appear }) => {
  const cam = cameraAt(events, t);
  const pop = interpolate(appear, [0, 1], [0.94, 1]);
  const s = cam.s * pop;
  return (
    <AbsoluteFill style={{ opacity: appear }}>
      <div style={{
        position: "absolute", left: 0, top: 0, width: W, height: H, transformOrigin: "0 0",
        transform: `translate(${W / 2 - cam.cx * s}px, ${H / 2 - cam.cy * s}px) scale(${s})`,
        borderRadius: 14, overflow: "hidden",
        boxShadow: "0 30px 80px rgba(0,0,0,.55), 0 0 0 1px rgba(143,192,255,.18)",
      }}>
        <OffthreadVideo src={staticFile(`${id}/screen.mp4`)} muted style={{ width: W, height: H, display: "block" }} />
      </div>
    </AbsoluteFill>
  );
};

const Captions: React.FC<{ events: Ev[]; voice: Voice; script: Script; t: number }> = ({ events, voice, script, t }) => {
  const line = [...events].reverse().find((e) => e.name === "line" && e.t <= t + 0.05);
  if (!line || !line.id) return null;
  const v = voice[line.id], into = t - line.t, last = v.duration + 0.35;
  if (into > last) return null;
  const text = script.lines.find((l) => l.id === line.id)?.text ?? "";
  const tokens = text.split(/\s+/);
  const n = v.words.length;
  const at = (k: number) => (n ? v.words[Math.min(n - 1, Math.round((k * n) / tokens.length))][0] : 0);
  const show = interpolate(into, [0, 0.18, last - 0.22, last], [0, 1, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  // a shot on something at the right (the agent's panel) keeps the captions to the left, clear of it
  const left = [...events].reverse().find((e) => e.name === "camera" && e.t <= t)?.cap === "left";
  return (
    <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: left ? "flex-start" : "center", padding: left ? "0 0 46px 56px" : "0 0 46px 0" }}>
      <div style={{
        opacity: show, transform: `translateY(${(1 - show) * 12}px)`, maxWidth: left ? 1020 : 1440, padding: "16px 30px", borderRadius: 16,
        background: "rgba(10,16,36,.82)", backdropFilter: "blur(10px)", boxShadow: "0 10px 30px rgba(0,0,0,.35), inset 0 0 0 1px rgba(143,192,255,.16)",
        fontFamily: FONT, fontSize: 36, fontWeight: 600, lineHeight: 1.3, color: INK, textAlign: "center", letterSpacing: 0.2,
      }}>
        {tokens.map((w, k) => (
          <span key={k} style={{ opacity: into >= at(k) - 0.05 ? 1 : 0.42, transition: "none" }}>{w}{k < tokens.length - 1 ? " " : ""}</span>
        ))}
      </div>
    </AbsoluteFill>
  );
};

const KeyCaps: React.FC<{ events: Ev[]; t: number }> = ({ events, t }) => {
  const { fps } = useVideoConfig();
  const k = [...events].reverse().find((e) => e.name === "key" && e.t - 0.1 <= t && t <= e.t + 1.4);
  if (!k) return null;
  const f = Math.round((t - (k.t - 0.1)) * fps);
  const pop = spring({ frame: f, fps, config: { damping: 14, stiffness: 180 } });
  const out = interpolate(t, [k.t + 1.1, k.t + 1.4], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const press = interpolate(t, [k.t - 0.02, k.t + 0.06, k.t + 0.2], [0, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: "center", paddingBottom: 150 }}>
      <div style={{
        opacity: Math.min(pop, out), transform: `scale(${0.7 + 0.3 * pop}) translateY(${press * 5}px)`,
        minWidth: 96, height: 96, padding: "0 28px", borderRadius: 18, display: "flex", alignItems: "center", justifyContent: "center",
        background: "linear-gradient(#ffffff, #e9eef8)", color: "#16191f", fontFamily: FONT, fontSize: 44, fontWeight: 700,
        boxShadow: `0 ${10 - press * 6}px 0 #b9c4da, 0 18px 40px rgba(0,0,0,.45), 0 0 0 ${2 + press * 4}px ${BLUE}`,
      }}>{k.label}</div>
    </AbsoluteFill>
  );
};

// Where the edit skipped a wait: how much time passed, so nothing looks faster than it is.
const Later: React.FC<{ events: Ev[]; t: number }> = ({ events, t }) => {
  const { fps } = useVideoConfig();
  const k = [...events].reverse().find((e) => e.name === "skip" && e.t - 0.05 <= t && t <= e.t + 2.4);
  if (!k) return null;
  const pop = spring({ frame: Math.round((t - k.t) * fps), fps, config: { damping: 16, stiffness: 160 } });
  const out = interpolate(t, [k.t + 2.0, k.t + 2.4], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const s = Math.round(k.seconds || 0), when = s >= 90 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`;
  return (
    <AbsoluteFill style={{ justifyContent: "flex-start", alignItems: "center", paddingTop: 34 }}>
      <div style={{
        opacity: Math.min(pop, out), transform: `translateY(${(1 - pop) * -16}px)`, display: "flex", alignItems: "center", gap: 14,
        padding: "12px 26px", borderRadius: 999, background: "rgba(10,16,36,.86)", color: INK, fontFamily: FONT, fontSize: 30, fontWeight: 600,
        boxShadow: `0 10px 30px rgba(0,0,0,.4), inset 0 0 0 1.5px ${BLUE}`,
      }}>
        <svg width="34" height="22" viewBox="0 0 34 22"><path d="M2 2l13 9-13 9zM18 2l13 9-13 9z" fill={BLUE_SOFT} /></svg>
        {when} later{k.label && k.label !== "later" ? <span style={{ color: BLUE_SOFT, fontWeight: 500 }}>· {k.label}</span> : null}
      </div>
    </AbsoluteFill>
  );
};

// A standing label in the corner, e.g. that the run is the free scripted demo.
const Tag: React.FC<{ text?: string; appear: number }> = ({ text, appear }) => !text ? null : (
  <AbsoluteFill style={{ justifyContent: "flex-start", alignItems: "flex-start", padding: "22px 30px" }}>
    <div style={{ opacity: appear * 0.92, padding: "8px 18px", borderRadius: 10, background: "rgba(10,16,36,.8)", color: BLUE_SOFT,
      fontFamily: FONT, fontSize: 21, fontWeight: 600, letterSpacing: 1.5, textTransform: "uppercase", boxShadow: "inset 0 0 0 1px rgba(143,192,255,.3)" }}>{text}</div>
  </AbsoluteFill>
);

const TitleCard: React.FC<{ script: Script }> = ({ script }) => {
  const f = useCurrentFrame();
  const { fps } = useVideoConfig();
  const rise = (d: number) => spring({ frame: f - d * fps, fps, config: { damping: 18, stiffness: 110 } });
  const out = interpolate(f / fps, [TITLE - 0.5, TITLE], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const lineW = interpolate(f / fps, [0.35, 1.2], [0, 220], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: smooth });
  return (
    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", opacity: out, transform: `scale(${1 + (1 - out) * 0.04})`, fontFamily: FONT }}>
      <Img src={staticFile("icon.png")} style={{ width: 150, height: 150, opacity: rise(0), transform: `translateY(${(1 - rise(0)) * 24}px)` }} />
      <div style={{ marginTop: 26, color: BLUE_SOFT, fontSize: 24, letterSpacing: 5, textTransform: "uppercase", fontWeight: 600, opacity: rise(0.15) }}>
        {script.kicker}
      </div>
      <div style={{ height: 3, width: lineW, background: BLUE, borderRadius: 2, margin: "20px 0 22px" }} />
      <div style={{ color: INK, fontSize: 92, fontWeight: 700, letterSpacing: -1, opacity: rise(0.3), transform: `translateY(${(1 - rise(0.3)) * 30}px)` }}>
        {script.title}
      </div>
    </AbsoluteFill>
  );
};

const EndCard: React.FC<{ tagline?: string }> = ({ tagline }) => {
  const f = useCurrentFrame();
  const { fps } = useVideoConfig();
  const a = spring({ frame: f, fps, config: { damping: 20, stiffness: 90 } });
  const b = spring({ frame: f - 0.3 * fps, fps, config: { damping: 20, stiffness: 90 } });
  return (
    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", fontFamily: FONT, opacity: interpolate(f, [0, 0.4 * fps], [0, 1], { extrapolateRight: "clamp" }) }}>
      <AbsoluteFill style={{ background: `radial-gradient(900px 600px at 50% 45%, ${NAVY_2}, ${NAVY})` }} />
      <Img src={staticFile("icon.png")} style={{ width: 170, height: 170, opacity: a, transform: `scale(${0.85 + 0.15 * a})` }} />
      {/* position: relative keeps it above the absolutely positioned background */}
      <div style={{ position: "relative", color: INK, fontSize: 68, fontWeight: 700, marginTop: 22, opacity: a }}>Oracle Studio</div>
      <div style={{ color: BLUE_SOFT, fontSize: 26, letterSpacing: 4, textTransform: "uppercase", marginTop: 14, opacity: b, transform: `translateY(${(1 - b) * 14}px)` }}>
        {tagline || "From the architect's plan to the plotted drawing set"}
      </div>
    </AbsoluteFill>
  );
};

// ---------------------------------------------------------------- audio

const musicVolume = (events: Ev[], voice: Voice, total: number) => (frame: number) => {
  const t = frame / FPS - SCREEN_IN;
  // duck under the voice, ramping over 0.35 s either side of each line
  let duck = 0;
  for (const e of events.filter((x) => x.name === "line")) {
    const end = e.t + voice[e.id!].duration;
    duck = Math.max(duck, interpolate(t, [e.t - 0.35, e.t, end, end + 0.35], [0, 1, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }));
  }
  // music.wav is about -11.6 LUFS and the voice about -21: these sit the bed ~9 dB under the voice between lines
  // and ~18 dB under it while speaking (the master then brings the whole mix to -16 LUFS)
  const base = interpolate(duck, [0, 1], [0.116, 0.041]);
  const fade = interpolate(frame / FPS, [0, 1.2, total - 2.4, total], [0, 1, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return base * fade;
};

// ---------------------------------------------------------------- the video

export const Demo: React.FC<DemoProps> = ({ id, timeline, voice, script }) => {
  const frame = useCurrentFrame();
  const t = frame / FPS - SCREEN_IN;                       // time in the recording
  const total = demoLength(timeline);
  const endAt = SCREEN_IN + timeline.duration - 0.4;
  const appear = interpolate(t, [0, 0.55], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: smooth });
  const ev = timeline.events;
  return (
    <AbsoluteFill style={{ background: NAVY }}>
      <Backdrop />
      <Sequence from={0} durationInFrames={Math.ceil(TITLE * FPS)} name="Title">
        <TitleCard script={script} />
      </Sequence>
      <Sequence from={Math.round(SCREEN_IN * FPS)} durationInFrames={Math.ceil((timeline.duration + 0.2) * FPS)} name="Screen">
        <Screen id={id} events={ev} t={Math.max(0, t)} appear={appear} />
        <KeyCaps events={ev} t={t} />
        <Later events={ev} t={t} />
        <Tag text={script.tag} appear={appear} />
        <Captions events={ev} voice={voice} script={script} t={t} />
      </Sequence>
      <Sequence from={Math.round(endAt * FPS)} name="End">
        <EndCard tagline={script.tagline} />
      </Sequence>

      <Audio src={staticFile("music.wav")} volume={musicVolume(ev, voice, total)} />
      {ev.filter((e) => e.name === "line").map((e) => (
        <Sequence key={e.id} from={Math.round((SCREEN_IN + e.t) * FPS)} name={`Voice ${e.id}`}>
          <Audio src={staticFile(`${id}/${e.id}.mp3`)} volume={1} />
        </Sequence>
      ))}
      {ev.filter((e) => e.name === "click" || e.name === "key").map((e, k) => (
        <Sequence key={`c${k}`} from={Math.round((SCREEN_IN + e.t) * FPS)} durationInFrames={FPS} name="Click">
          <Audio src={staticFile("click.wav")} volume={e.name === "key" ? 0.5 : 0.35} />
        </Sequence>
      ))}
    </AbsoluteFill>
  );
};
