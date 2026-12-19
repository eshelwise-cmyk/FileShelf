"""Puts the important lines of a test log on the run's page, where anyone can read them."""

import re
import sys
from pathlib import Path

for name in sys.argv[1:]:
    file = Path(name)
    text = file.read_text(encoding="utf-8", errors="replace") if file.exists() else "(no output)"
    if file.suffix == ".json":
        lines = text.splitlines()
    else:
        keep = re.compile(r"FAIL|Error|error|failed|passed|ALL OK|EVERYTHING|SOMETHING|Traceback|note:|HDR|missing")
        lines = [x for x in text.splitlines() if keep.search(x)] or text.splitlines()[-30:]
    body = "%0A".join(x.replace("%", "%25") for x in lines)[:30000]
    print(f"::notice title={file.name}::{body}")
