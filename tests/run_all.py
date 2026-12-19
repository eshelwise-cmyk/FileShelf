"""Runs every test. Needs the converters installed.

The first three only check results, so they run side by side. The app test measures how
smooth the animation is, so it gets the computer to itself.
"""

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def start(name):
    log = open(Path(tempfile.gettempdir()) / f"fileshelf-{name}.log", "w+", encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    env.pop("FILESHELF_HOME", None)
    return name, time.time(), log, subprocess.Popen([sys.executable, str(HERE / f"{name}.py")], stdout=log, stderr=subprocess.STDOUT, env=env)


def finish(job):
    name, began, log, proc = job
    code = proc.wait()
    log.seek(0)
    print(f"\n######## {name}: {'passed' if code == 0 else 'FAILED'} ({time.time() - began:.0f}s)\n{log.read()}", flush=True)
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    jobs = [start(n) for n in ("test_quality", "test_files", "test_formats")]
    codes = [finish(j) for j in jobs]
    codes.append(finish(start("test_app")))
    print("EVERYTHING PASSED" if not any(codes) else "SOMETHING FAILED")
    sys.exit(any(codes))
