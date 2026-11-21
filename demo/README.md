# Oracle demo videos

Scripted, repeatable product demos of Oracle Studio: recorded from a script, edited in code, mastered for the web.

## Once per computer

```
cd demo
npm install
pip install edge-tts numpy scipy
```

Rendering uses the Edge that ships with Windows; nothing else to install.

## Make a demo

```
cd demo
python tools/make_voice.py scripts/rename-grid.json   # narration (+ word timings for captions)
node record/rename-grid.mjs                            # record the take (about 40 s)
node tools/master.mjs rename-grid                      # render + master -> out/rename-grid.mp4 and .srt
```

`npm run studio` opens Remotion Studio to scrub through the edit before rendering.
`python tools/make_music.py 60` rebuilds the music bed (only needed if you change it).

## What each part does

| Step | File | Notes |
|---|---|---|
| Script | `scripts/<id>.json` | One entry per narration line. `text` is the caption; `say` (optional) is what the voice reads, e.g. "C prime" for C′. Voice: `en-GB-RyanNeural` (Microsoft neural TTS, via edge-tts; the script text is sent to Microsoft's speech service). |
| Sandbox | `tools/make_sandbox.py` | Copies Studio and the demo project into `demo/sandbox/`. Every take starts from the same state, and your real `projects/` are never touched. |
| Recording | `record/recorder.mjs`, `record/<id>.mjs` | Drives Studio in Edge at 1920×1080 with 2× pixels, so 4K frames for sharp zooms. Draws a smooth cursor with click ripples. Each step waits for its narration line, and actions can land on a spoken word (`rec.atWord`). Logs every camera move, click and key to `public/<id>/timeline.json`. |
| Edit | `src/Demo.tsx` | Title card, then the recording framed on Oracle's navy with eased camera moves, word-by-word captions, keycaps for shortcuts, click sounds, and the end card with the logo and tagline. Music ducks under the voice. |
| Master | `tools/master.mjs` | Two-pass loudness normalisation to -16 LUFS / -1.5 dBTP, BT.709 H.264 1080p60, `+faststart`, plus an `.srt` caption file. |
| Music | `tools/make_music.py` | An original calm ambient bed (96 BPM, D major, pads + soft pluck arpeggio, no drums), synthesised from scratch, so there is nothing to license. |

## A new demo

1. Write `scripts/<id>.json` (short lines; one action per line).
2. Copy `record/rename-grid.mjs` to `record/<id>.mjs` and script the actions. Point the camera with `rec.camera(box)` (page pixels) or `rec.camera(null)` for the full screen.
3. Add the id to `DEMOS` in `src/Root.tsx`.
4. Run the three commands above. Check stills with `npx remotion still src/index.ts <id> out/check.png --frame=<n>`.
