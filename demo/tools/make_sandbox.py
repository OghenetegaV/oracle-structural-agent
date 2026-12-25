"""Copy Oracle Studio and one project into demo/sandbox, so a demo recording never touches the real projects.

Studio keeps its projects and drawings beside the code (projects/, input_dwgs/), so the sandbox is a copy
of the code with its own copies of the demo drawing and project. Run again to reset the demo to its start.

    python demo/tools/make_sandbox.py ["drawing name without extension"]
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SANDBOX = ROOT / "demo" / "sandbox"
DEFAULT = "1st Flr, 2nd Flr and Roof GAs with voids"


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
    SANDBOX.mkdir(parents=True, exist_ok=True)
    for old in SANDBOX.iterdir():           # empty it, but keep the folder (a shell may be sitting in it)
        shutil.rmtree(old) if old.is_dir() else old.unlink()
    shutil.copytree(ROOT / "oracle", SANDBOX / "oracle", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for f in ("config.py", "company_standards.json"):
        if (ROOT / f).exists():
            shutil.copy2(ROOT / f, SANDBOX / f)
    (SANDBOX / "input_dwgs").mkdir()
    (SANDBOX / "projects").mkdir()
    # the office drawings in input_dwgs, or a public sample (samples/), e.g. "Sample - two-storey house (synthetic)"
    drawings = [p for d in ("input_dwgs", "samples") for p in (ROOT / d).glob(f"{name}*") if p.is_file()]
    projects = [p for p in (ROOT / "projects").glob(f"{name}.*") if p.is_file()]
    if not drawings:
        raise SystemExit(f"No drawing called {name} in input_dwgs or samples.")
    for p in drawings:
        shutil.copy2(p, SANDBOX / "input_dwgs" / p.name)
    for p in projects:
        shutil.copy2(p, SANDBOX / "projects" / p.name)
    print(f"Sandbox ready: {len(drawings)} drawing file(s), {len(projects)} project file(s) for {name}.")


if __name__ == "__main__":
    main()
