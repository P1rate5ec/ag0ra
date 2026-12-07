"""Score wrapper that runs INSIDE the sealed Neutral Ground container. Standard library only.

Invoked as `python -I -c <this source> <schema_json> <entrypoint> <data_dir> <out_dir> <work_dir>`.
It runs the model owner's scoring entrypoint (`python -I <entrypoint> <data_dir>`, cwd `<work_dir>`) and reads
ONE JSON object from its stdout (capped). The entrypoint's stderr is discarded. The sheet is then checked against
the agreed schema with the same rules as `score.sheet.validate_sheet` (exactly the agreed fields, numbers only,
in range, rounded to the agreed precision, <= 1 KB); `/out` is emptied and only `sheet.json` (canonical JSON) is
written. Exit 0 = sheet written; 3 = invalid sheet (nothing written); 4 = the entrypoint failed or timed out.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import signal
import subprocess
import sys
import threading

MAX_STDOUT = 65_536
MAX_BYTES = 1024


def canonical(sheet: dict) -> bytes:
    return json.dumps(sheet, sort_keys=True, separators=(",", ":")).encode()


def validate(schema: dict, sheet: object) -> dict:
    fields = {f["name"]: f for f in schema["fields"]}
    if not isinstance(sheet, dict) or set(sheet) != set(fields):
        raise ValueError("sheet must have exactly the agreed fields")
    out = {}
    for name, f in fields.items():
        v = sheet[name]
        if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
            raise ValueError(f"{name}: numbers only")
        if not f["min"] <= v <= f["max"]:
            raise ValueError(f"{name}: out of range")
        out[name] = round(float(v), f["decimals"]) if f["decimals"] else round(v)
    if len(canonical(out)) > MAX_BYTES:
        raise ValueError("sheet too large")
    return out


def parse(stdout: bytes) -> object:
    text = stdout.decode("utf-8", errors="replace").strip()
    try:
        return json.loads(text)
    except ValueError:
        lines = [x for x in text.splitlines() if x.strip()]
        return json.loads(lines[-1]) if lines else None


def clear(out_dir: str) -> None:
    for name in os.listdir(out_dir):
        path = os.path.join(out_dir, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.unlink(path)


def main(argv: list[str]) -> int:
    schema, entry, data_dir, out_dir, work_dir = json.loads(argv[0]), argv[1], argv[2], argv[3], argv[4]
    timeout = float(argv[5]) if len(argv) > 5 else 600.0
    proc = subprocess.Popen([sys.executable, "-I", entry, data_dir], cwd=work_dir, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)

    def kill() -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # the whole group: leftovers must not write after us
        except OSError:
            pass

    timer = threading.Timer(timeout, kill)
    timer.start()
    stdout = proc.stdout.read(MAX_STDOUT + 1) if proc.stdout else b""
    if len(stdout) > MAX_STDOUT:
        kill()
    code = proc.wait()
    timer.cancel()
    kill()
    clear(out_dir)
    if code != 0 or len(stdout) > MAX_STDOUT:
        return 4
    try:
        sheet = validate(schema, parse(stdout))
    except (ValueError, TypeError, KeyError):
        return 3
    with open(os.path.join(out_dir, "sheet.json"), "wb") as f:
        f.write(canonical(sheet))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
