"""Traveling Analysis wrapper that runs INSIDE the locked container on the data owner's machine. Stdlib only.

`python -I -c <source> <archive> <entrypoint> <data_dir> <out_dir> <work_dir> <max_bytes> <timeout_s>`
1. Unpacks the sealed archive (tar.gz) into `<work_dir>/code`, refusing absolute paths, `..`, links, devices
   and oversized content (the control plane already checked its sha256 against the seal).
2. Runs `python -I <code>/<entrypoint> <data_dir>` (cwd = the code dir; data is a read-only mount; no network).
   Its stdout is the result (a JSON object {"columns": [...], "rows": [[...]]}), capped at max_bytes while read;
   its stderr is discarded (it could carry data).
3. Empties `<out_dir>` and writes only `result.json`. Exit 0 = written; 4 = entrypoint failed or timed out;
   5 = output over the cap; 6 = unsafe archive.
The control plane then enforces the declared schema and small-cell suppression, and the owner approves.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tarfile
import threading

MAX_UNPACKED = 200 * 1024 * 1024


def unpack(archive: str, dest: str) -> None:
    os.makedirs(dest, exist_ok=True)
    total = 0
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getmembers()
        for m in members:
            parts = m.name.split("/")
            if m.name.startswith("/") or ".." in parts or not (m.isfile() or m.isdir()):
                raise ValueError("unsafe archive member")
            total += m.size
            if total > MAX_UNPACKED:
                raise ValueError("archive unpacks too large")
        for m in members:
            target = os.path.join(dest, m.name)
            if m.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target) or dest, exist_ok=True)
            src = tf.extractfile(m)
            with open(target, "wb") as fh:
                shutil.copyfileobj(src, fh)  # type: ignore[misc]


def clear(out_dir: str) -> None:
    for name in os.listdir(out_dir):
        path = os.path.join(out_dir, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.unlink(path)


def main(argv: list[str]) -> int:
    archive, entry, data_dir, out_dir, work_dir = argv[0], argv[1], argv[2], argv[3], argv[4]
    max_bytes, timeout = int(argv[5]), float(argv[6])
    code_dir = os.path.join(work_dir, "code")
    try:
        unpack(archive, code_dir)
    except (ValueError, tarfile.TarError, OSError):
        clear(out_dir)
        return 6
    entry_path = os.path.join(code_dir, entry)
    if not os.path.isfile(entry_path):
        clear(out_dir)
        return 6
    proc = subprocess.Popen([sys.executable, "-I", entry_path, data_dir], cwd=code_dir, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)

    def kill() -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # the whole group: leftovers must not write after us
        except OSError:
            pass

    timer = threading.Timer(timeout, kill)
    timer.start()
    stdout = proc.stdout.read(max_bytes + 1) if proc.stdout else b""
    if len(stdout) > max_bytes:
        kill()
    code = proc.wait()
    timer.cancel()
    kill()
    clear(out_dir)
    if len(stdout) > max_bytes:
        return 5
    if code != 0:
        return 4
    with open(os.path.join(out_dir, "result.json"), "wb") as fh:
        fh.write(stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
