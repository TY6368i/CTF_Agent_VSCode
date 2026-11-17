"""Local development helpers. Does not call a model or execute Kali commands."""
import argparse
import os
import platform
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from desktop_agent.settings import data_dir, load_settings
from desktop_agent.protocol import write_json


def main(argv=None):
    parser = argparse.ArgumentParser(description="CTF Agent development helpers")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("doctor")
    model = sub.add_parser("model")
    model.add_argument("name")
    args = parser.parse_args(argv)
    if args.action == "model":
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", args.name):
            parser.error("Use a valid model ID without spaces or control characters.")
        folder = data_dir()
        settings = load_settings(folder)
        settings["codex_model"] = args.name
        write_json(folder / "settings.json", settings)
        print("Model saved:", args.name)
        print("Restart the app to apply. Model availability depends on your account.")
        return 0
    print("OS:", platform.system())
    print("Python:", platform.python_version())
    print("Interpreter:", sys.executable)
    print("Project:", ROOT)
    for command in ("node", "codex", "ssh"):
        print(command + ":", shutil.which(command) or "NOT FOUND on PATH")
    print("Settings exist:", (data_dir() / "settings.json").is_file())
    print("Run logs:", data_dir() / "runs")
    print("This check does not verify login, SSH connectivity, GUI, or model access.")
    if sys.platform != "win32":
        print("The desktop app requires Windows. Offline tests can run here.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

