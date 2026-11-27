import sys
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def pythonw() -> Path:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return candidate if candidate.exists() else exe

def default_desktop() -> Path:
    profile = Path(os.environ.get("USERPROFILE", str(Path.home())))
    return profile / "Desktop"

def make_vbs(desktop: Path, pyw: Path) -> str:
    lines = [
        "Set sh = CreateObject(\"WScript.Shell\")",
        "Set fso = CreateObject(\"Scripting.FileSystemObject\")",
        "desktop = \"" + str(desktop).replace("\\", "\\\\") + "\"",
        "",
        "Sub MakeLink(name, target, args, icon, workdir, style, desc)",
        "  Set lnk = sh.CreateShortcut(desktop & \"\\\" & name & \".lnk\")",
        "  lnk.TargetPath = target",
        "  lnk.Arguments = args",
        "  lnk.IconLocation = icon",
        "  lnk.WorkingDirectory = workdir",
        "  lnk.WindowStyle = style",
        "  lnk.Description = desc",
        "  lnk.Save",
        "End Sub",
        "",
        "pythonw = \"" + str(pyw).replace("\\", "\\\\") + "\"",
        "root = \"" + str(ROOT).replace("\\", "\\\\") + "\"",
        'shell = "shell32.dll,131"',
        'edge = "msedge.exe,0"',
        '',
        'MakeLink "DuckAI API - Запустить", pythonw, "" & chr(34) & root & "\\scripts\\launch.py" & chr(34) & "", shell, root, 7, "Start duckai-web2api and open the web UI"',
        'MakeLink "DuckAI API - Открыть", shell, "http://127.0.0.1:8788/", shell, root, 1, "Open duckai-web2api web UI"',
        'MakeLink "DuckAI API - Остановить", pythonw, "" & chr(34) & root & "\\scripts\\stop.py" & chr(34) & "", shell, root, 7, "Stop the duckai-web2api server"',
        '',
        'WScript.Echo "ok"',
    ]
    return "\n".join(lines)

def main() -> int:
    parser = __import__('argparse').ArgumentParser()
    parser.add_argument("--desktop", help="desktop directory (default: %USERPROFILE%\\Desktop)")
    args = parser.parse_args()

    desktop = Path(args.desktop) if args.desktop else Path(os.environ.get("USERPROFILE", str(Path.home())))
    if not desktop.exists():
        print(f"desktop not found: {desktop}")
        return 1

    script = make_vbs(desktop, pythonw())
    tmp = Path(tempfile.gettempdir()) / "duckai_shortcuts.vbs"
    tmp.write_text(script, encoding="utf-16")
    result = subprocess.run(["cscript", "//nologo", str(tmp)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    tmp.unlink(missing_ok=True)
    if result.returncode != 0 or "ok" not in (result.stdout or ""):
        print("cscript failed")
        print(result.stdout)
        print(result.stderr)
        return 1
    for name in ("DuckAI API - Запустить", "DuckAI API - Открыть", "DuckAI API - Остановить"):
        path = desktop / f"{name}.lnk"
        print(("created  " if path.exists() else "missing  ") + str(path))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())