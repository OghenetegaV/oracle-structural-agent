"""Narration for one demo script: an mp3 per line (Microsoft neural TTS via edge-tts) and the word timings.

Writes public/<id>/<line>.mp3 and public/<id>/voice.json ({line: {duration, words: [[start, end, word]]}}),
which the recorder uses to pace each step and the video uses for captions. A line's "say" (when given) is
what the voice reads, e.g. "C prime" for a caption's "C′".

    python demo/tools/make_voice.py demo/scripts/rename-grid.json
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import edge_tts

DEMO = Path(__file__).resolve().parents[1]


async def line(text: str, voice: str, rate: str, out: Path) -> dict:
    com = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    words, audio = [], bytearray()
    async for chunk in com.stream():
        if chunk["type"] == "audio":
            audio += chunk["data"]
        elif chunk["type"] == "WordBoundary":
            start = chunk["offset"] / 1e7
            words.append([round(start, 3), round(start + chunk["duration"] / 1e7, 3), chunk["text"]])
    out.write_bytes(bytes(audio))
    # edge-tts mp3 is 48 kbit/s CBR: the length follows from the size
    return {"duration": round(len(audio) * 8 / 48000, 3), "words": words}


async def main() -> None:
    script = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out = DEMO / "public" / script["id"]
    out.mkdir(parents=True, exist_ok=True)
    result = {}
    for ln in script["lines"]:
        result[ln["id"]] = await line(ln.get("say", ln["text"]), ln.get("voice", script["voice"]), ln.get("rate", script.get("rate", "+0%")), out / f"{ln['id']}.mp3")
        print(f"{ln['id']:>8}: {result[ln['id']]['duration']:.2f} s")
    (out / "voice.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    (out / "script.json").write_text(json.dumps(script, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
