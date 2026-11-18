"""Builds OracleSetup.exe: Oracle Studio with its own Python, for a colleague's Windows computer.

    python packaging/build_installer.py

What goes in (nothing in Oracle itself is changed; its source files are copied as they are):
  python/   a private copy of this computer's Python (the interpreter and standard library only, no tests,
            docs or Tk), with Oracle's packages installed into it fresh from PyPI (requirements.txt);
  app/      Oracle's files: the code, its templates, skills, web interface, logos and guides. Not your projects,
            drawings, outputs, logs, tests or .env (your API key never leaves this computer);
  Oracle Studio.cmd, the launcher (the same as Launch Oracle.bat, with the private Python), and the icon.

The payload is zipped with the install and uninstall scripts (packaging/install.ps1, uninstall.ps1) and wrapped by
IExpress, which comes with Windows, into one self-extracting OracleSetup.exe in packaging/dist/. The installer puts
Oracle in the user's own AppData (no administrator needed), adds Start menu and desktop shortcuts and an entry in
Apps & features, and keeps the user's projects, drawings and API key when it updates or uninstalls.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = HERE / "build"
STAGE = BUILD / "Oracle"
DIST = HERE / "dist"

# the parts of the Python installation Oracle does not use
PY_SKIP_TOP = {"Doc", "include", "libs", "Scripts", "tcl", "Tools", "NEWS.txt"}
PY_SKIP_LIB = {"test", "idlelib", "tkinter", "turtledemo", "site-packages", "ensurepip", "venv", "lib2to3"}

# what of the Oracle folder stays behind: the engineer's own data, secrets, and development files
APP_SKIP_TOP = {".git", ".env", "projects", "input_dwgs", "logs", "output_json", "output_dxf", "output_dwg",
                "output_staad", "output_lisp", "tests", "sample_details_dwg", "packaging", ".pytest_cache", ".claude",
                ".vscode", ".idea", "docs",
                # the launchers call the system Python, which the other computer does not have (the installer
                # brings its own launcher), and the classic wizard's scripts are not part of Studio
                "Launch Oracle.bat", "Launch Oracle (classic wizard).bat", "oracle_wizard.py", "oracle_pipeline.py",
                "claude_ga_generator.py", "design_module.py", "dwg_detail_generator.py", "dxf_parser.py",
                "ga_dxf_parser.py", "ga_sketch.py", "generate_test_dwg.py", "lisp_detail_generator.py", "ml_sketch.py",
                "oracle_log.py", "staad_integration.py", "staad_mock.py", "staad_v8i_integration.py",
                "test_conversion.py", "config.py", "company_standards.json"}
APP_SKIP_NAMES = {"__pycache__"}
APP_SKIP_SUFFIX = {".pyc", ".dwl", ".dwl2", ".bak", ".tmp", ".log"}


def say(text: str) -> None:
    print(text, flush=True)


def copy_python() -> Path:
    src = Path(sys.base_prefix)
    dst = STAGE / "python"
    say(f"Copying Python {sys.version.split()[0]} from {src}")

    def ignore(folder, names):
        here = Path(folder)
        out = {n for n in names if n in APP_SKIP_NAMES}
        if here == src:
            out |= {n for n in names if n in PY_SKIP_TOP}
        if here == src / "Lib":
            out |= {n for n in names if n in PY_SKIP_LIB}
        return out
    shutil.copytree(src, dst, ignore=ignore)
    (dst / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)
    return dst


def install_packages(py: Path) -> None:
    site = py / "Lib" / "site-packages"
    say("Installing Oracle's packages from PyPI (requirements.txt)")
    subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
                    "--only-binary=:all:", "--target", str(site), "-r", str(ROOT / "requirements.txt")], check=True)
    for folder in site.rglob("__pycache__"):
        shutil.rmtree(folder, ignore_errors=True)
    shutil.rmtree(site / "bin", ignore_errors=True)


def copy_app() -> None:
    dst = STAGE / "app"
    say("Copying Oracle's files")

    def ignore(folder, names):
        here = Path(folder)
        out = {n for n in names if n in APP_SKIP_NAMES or Path(n).suffix.lower() in APP_SKIP_SUFFIX}
        if here == ROOT:
            out |= {n for n in names if n in APP_SKIP_TOP}
        return out
    shutil.copytree(ROOT, dst, ignore=ignore)
    for folder in ("projects", "input_dwgs"):
        (dst / folder).mkdir(exist_ok=True)


def write_launcher() -> None:
    (STAGE / "Oracle Studio.cmd").write_text(
        "@echo off\r\n"
        "title Oracle Studio\r\n"
        "rem Oracle Studio with its own Python: nothing else on this computer is used or changed.\r\n"
        "set PYTHONNOUSERSITE=1\r\n"
        "set PYTHONPATH=\r\n"
        "set PYTHONHOME=\r\n"
        "cd /d \"%~dp0app\"\r\n"
        "\"%~dp0python\\python.exe\" -m oracle.studio\r\n"
        "if errorlevel 1 pause\r\n", encoding="ascii")


def write_icon() -> None:
    from PIL import Image
    src = ROOT / "assets" / "logos" / "icon-transparent.png"
    im = Image.open(src).convert("RGBA")
    im = im.crop(im.getbbox())
    side = max(im.size)
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    square.save(STAGE / "oracle.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def check_bundle() -> None:
    """The bundled Python on its own (no user site-packages) must import and start everything Studio uses."""
    say("Checking the bundle starts on its own")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env["PYTHONNOUSERSITE"] = "1"
    code = ("import sys, pathlib; import ezdxf, anthropic, matplotlib, shapely, fastapi, uvicorn, PIL;"
            f"assert pathlib.Path(ezdxf.__file__).resolve().is_relative_to(pathlib.Path(r'{STAGE}').resolve()), ezdxf.__file__;"
            "import oracle.studio.server as s; s.create_app();"
            "import oracle.studio.detailing.run, oracle.studio.detailing.preview;"
            "import win32com.client; print('bundle ok', sys.version.split()[0])")
    out = subprocess.run([str(STAGE / "python" / "python.exe"), "-c", code], cwd=STAGE / "app", env=env,
                         capture_output=True, text=True)
    if out.returncode:
        raise SystemExit("The bundle does not start:\n" + out.stdout + out.stderr)
    say(out.stdout.strip().splitlines()[-1])


def version() -> str:
    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        rev = ""
    return date.today().strftime("%Y.%m.%d") + (f" ({rev})" if rev else "")


def make_payload(ver: str) -> Path:
    (STAGE / "VERSION.txt").write_text(ver + "\n", encoding="ascii")
    payload = BUILD / "payload.zip"
    say("Packing the payload")
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(STAGE.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(STAGE).as_posix())
    return payload


def make_setup(payload: Path, ver: str) -> Path:
    """One self-extracting OracleSetup.exe with IExpress (part of Windows): it unpacks the payload and the install
    script to a temporary folder and runs the script."""
    import tempfile
    DIST.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="oracle_iexpress_"))      # IExpress cannot take paths with spaces
    src = work / "setup"
    src.mkdir()
    shutil.copy(payload, src / "payload.zip")
    shutil.copy(HERE / "install.ps1", src / "install.ps1")
    (src / "install.cmd").write_text(
        "@echo off\r\n"
        "powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"%~dp0install.ps1\" -Payload \"%~dp0payload.zip\"\r\n",
        encoding="ascii")
    final = DIST / "OracleSetup.exe"
    if final.exists():
        final.unlink()
    target = work / "OracleSetup.exe"
    sed = work / "oracle.sed"
    sed.write_text(f"""[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=0
HideExtractAnimation=0
UseLongFileName=1
InsideCompressed=0
CAB_FixedSize=0
CAB_ResvCodeSigning=0
RebootMode=N
InstallPrompt=%InstallPrompt%
DisplayLicense=%DisplayLicense%
FinishMessage=%FinishMessage%
TargetName=%TargetName%
FriendlyName=%FriendlyName%
AppLaunched=%AppLaunched%
PostInstallCmd=%PostInstallCmd%
AdminQuietInstCmd=%AdminQuietInstCmd%
UserQuietInstCmd=%UserQuietInstCmd%
SourceFiles=SourceFiles
[Strings]
InstallPrompt=Install Oracle Studio {ver}?
DisplayLicense=
FinishMessage=
TargetName={target}
FriendlyName=Oracle Studio
AppLaunched=cmd.exe /c install.cmd
PostInstallCmd=<None>
AdminQuietInstCmd=
UserQuietInstCmd=
FILE0="payload.zip"
FILE1="install.ps1"
FILE2="install.cmd"
[SourceFiles]
SourceFiles0={src}\\
[SourceFiles0]
%FILE0%=
%FILE1%=
%FILE2%=
""", encoding="ascii")
    say("Wrapping it into OracleSetup.exe (IExpress)")
    # IExpress reports failure by its exit code even when it has made the file: judge by the file
    subprocess.run([str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "iexpress.exe"), "/N", "/Q", str(sed)],
                   cwd=work)
    if not target.exists():
        raise SystemExit("IExpress did not make OracleSetup.exe")
    shutil.move(str(target), final)
    shutil.rmtree(work, ignore_errors=True)
    return final


def main() -> None:
    if "--wrap-only" in sys.argv:                          # the payload is built: make OracleSetup.exe again
        ver = (STAGE / "VERSION.txt").read_text(encoding="ascii").strip()
        setup = make_setup(BUILD / "payload.zip", ver)
        say(f"Done: {setup} ({setup.stat().st_size / 1e6:.0f} MB), version {ver}")
        return
    if BUILD.exists():
        shutil.rmtree(BUILD)
    STAGE.mkdir(parents=True)
    py = copy_python()
    install_packages(py)
    copy_app()
    shutil.copy(HERE / "uninstall.ps1", STAGE / "uninstall.ps1")
    write_launcher()
    write_icon()
    check_bundle()
    ver = version()
    payload = make_payload(ver)
    setup = make_setup(payload, ver)
    say(f"Done: {setup} ({setup.stat().st_size / 1e6:.0f} MB), version {ver}")


if __name__ == "__main__":
    main()
