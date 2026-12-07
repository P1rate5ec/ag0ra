"""ContainerGroundProvider: each Neutral Ground session is a host directory plus one sealed container per run.

Per run: a fresh container with no network, a read-only root filesystem, private tmpfs `/work`, `/tmp` and `/out`,
all capabilities dropped, no-new-privileges, a non-root user, CPU/memory/pids/nofile limits, the image pinned by
digest when configured, and each group's staged inputs bind-mounted read-only at `/in/a` and `/in/b`. PID 1 is
an idle keeper; the job runs via `exec` under a wall-clock timeout. Afterwards only `/out` is read (as a tar
stream, parsed defensively: regular files only, no absolute or `..` paths, file-count and size caps) and the
files are HELD on the host under the session directory. They are never returned by `run`: the control plane
turns each one into a 2-of-2 export request and only a released export can be read (`read_output`).
The job's stdout/stderr are discarded (they could carry the other side's data). Destroy force-removes every
container of the session and deletes the session directory.

What this does NOT give (see README): the host operator (Agora) can still read staged inputs and memory. That
needs confidential-computing hardware with remote attestation, so `attested` is always False here.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import stat
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from agora.core.ids import new_id, utcnow

from .config import NgSettings
from .docker_client import ContainerSpec, DockerClient, Mount

SAFE_PART = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
SLOTS = ("a", "b")
LABEL = "agora.ng.ref"
ONESHOT_PREFIX = "ngjob"


class GroundError(RuntimeError):
    pass


def safe_name(name: str) -> str:
    """A relative path of safe components (no '..', no absolute paths). Raises GroundError otherwise."""
    p = PurePosixPath(name.strip())
    parts = [x for x in p.parts if x not in ("", ".")]
    if not parts or p.is_absolute() or len(parts) > 8 or any(x == ".." or not SAFE_PART.match(x) for x in parts):
        raise GroundError(f"unsafe file name: {name[:80]!r}")
    return "/".join(parts)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fits(outputs: list[dict], schema: dict) -> bool:
    files = schema.get("files")
    if files is not None and any(o["name"] not in files for o in outputs):
        return False
    cap = schema.get("max_total_bytes")
    return not (cap and sum(int(o["size"]) for o in outputs) > int(cap))


@dataclass
class ContainerGroundProvider:
    client: DockerClient
    settings: NgSettings = field(default_factory=NgSettings)
    name: str = "container"

    # ---- paths -------------------------------------------------------------------------------------------
    def _root(self, ref: str) -> Path:
        if not SAFE_PART.match(ref):
            raise GroundError("bad ref")
        return Path(self.settings.work_dir) / ref

    def _live_root(self, ref: str) -> Path:
        root = self._root(ref)
        if not root.is_dir():
            raise GroundError("ground not found (destroyed?)")
        return root

    # ---- GroundProvider ----------------------------------------------------------------------------------
    def provision(self, session_id: str, group_ids: list[str], ttl_days: int) -> dict:
        image = self.settings.image_ref()
        image_id = self.client.ensure_image(image, self.settings.pull_missing)
        # one-shot grounds get their own prefix so a crashed process's leftovers can be swept (sweep_stale)
        ref = new_id(ONESHOT_PREFIX if session_id.startswith("oneshot:") else "ng")
        root = self._root(ref)
        Path(self.settings.work_dir).mkdir(mode=0o700, parents=True, exist_ok=True)
        root.mkdir(mode=0o700)
        for slot in SLOTS:
            d = root / "in" / slot
            d.mkdir(parents=True)
            d.chmod(0o755)  # the mount point itself; the container user only needs to read it
        (root / "held").mkdir(mode=0o700)
        return {"ref": ref, "endpoint": f"container://{ref}", "attested": False, "attestation": None,
                "image": image, "image_id": image_id}

    def destroy(self, ref: str) -> dict:
        root = self._root(ref)
        removed = self.client.remove_labeled(f"{LABEL}={ref}")
        files = sum(len(fs) for _, _, fs in os.walk(root)) if root.exists() else 0
        if root.exists():
            shutil.rmtree(root)
        at = utcnow().isoformat()
        gone = not root.exists()
        digest = _sha(f"container-destroy|{ref}|{at}|{len(removed)}|{files}".encode())
        return {"destroyed": gone, "evidence": {"provider": self.name, "at": at, "containers_removed": len(removed),
                                                "files_deleted": files, "digest": digest,
                                                "note": "files unlinked, not securely overwritten"}}

    # ---- runnable ground ---------------------------------------------------------------------------------
    def stage(self, ref: str, slot: str, name: str, data: bytes) -> dict:
        if slot not in SLOTS:
            raise GroundError("bad slot")
        if len(data) > self.settings.max_input_mb * 1024 * 1024:
            raise GroundError("input too large")
        rel = safe_name(name)
        base = self._live_root(ref) / "in" / slot
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        for d in [path.parent, *path.parent.parents]:
            if d == base or base not in d.parents:
                break
            d.chmod(0o755)
        if path.exists():
            path.chmod(0o600)
        path.write_bytes(data)
        path.chmod(0o444)
        return {"sha256": _sha(data), "size": len(data)}

    def build_spec(self, ref: str, run_id: str, timeout_s: int) -> ContainerSpec:
        s, root = self.settings, self._live_root(ref)
        uid, _, gid = s.run_user.partition(":")
        own = f"uid={uid},gid={gid or uid},mode=0700"
        return ContainerSpec(
            name=f"agora-ng-{ref}-{run_id}"[:120], image=s.image_ref(), keeper=["sleep", str(timeout_s + 120)],
            user=s.run_user, cpus=s.cpus, memory_mb=s.memory_mb, pids_limit=s.pids_limit, nofile_limit=s.nofile_limit,
            tmpfs={"/work": f"rw,nosuid,nodev,size={s.work_tmpfs_mb}m,{own}",
                   "/tmp": f"rw,nosuid,nodev,noexec,size=16m,{own}",
                   "/out": f"rw,nosuid,nodev,noexec,size={s.out_tmpfs_mb}m,{own}"},
            mounts=[Mount(str(root / "in" / slot), f"/in/{slot}", read_only=True) for slot in SLOTS],
            env={"HOME": "/work", "TMPDIR": "/tmp", "PYTHONDONTWRITEBYTECODE": "1", "AGORA_OUT": "/out"},
            labels={LABEL: ref, "agora.ng.run": run_id})

    def staged_hashes(self, ref: str) -> dict[str, list[str]]:
        """{slot: sorted sha256 of every staged file} (what the job will see at /in/a and /in/b)."""
        root = self._live_root(ref) / "in"
        out: dict[str, list[str]] = {}
        for slot in SLOTS:
            base = root / slot
            out[slot] = sorted(_sha(p.read_bytes()) for p in base.rglob("*") if p.is_file() and not p.is_symlink())
        return out

    def check_inputs(self, ref: str, allowed: dict[str, list[str]], exact: bool) -> None:
        """Refuse to run unless the staged files are exactly (exact) or only (subset) the approved hashes."""
        staged = self.staged_hashes(ref)
        for slot in SLOTS:
            want = sorted(allowed.get(slot, []))
            have = staged.get(slot, [])
            if (exact and have != want) or (not exact and not set(have) <= set(want)):
                raise GroundError("staged inputs do not match the approved input hashes")

    def run(self, ref: str, run_id: str, command: list[str], timeout_s: int | None = None, *,
            inputs: dict[str, list[str]] | None = None, inputs_exact: bool = False,
            output_schema: dict | None = None) -> dict:
        """Run `command` in a fresh sealed container. Returns status, exit code, duration and the HELD outputs
        as [{name, sha256, size}] (never their bytes). With `inputs` ({slot: [sha256]}) the staged files are checked
        first; with `output_schema` ({files?, max_total_bytes?}) outputs outside it are deleted and the run is
        `output_rejected`."""
        if not command or not all(isinstance(c, str) and c for c in command):
            raise GroundError("command must be a non-empty list of strings")
        if not SAFE_PART.match(run_id):
            raise GroundError("bad run id")
        if inputs is not None:
            self.check_inputs(ref, inputs, inputs_exact)
        timeout = max(1, min(timeout_s or self.settings.timeout_s, self.settings.max_timeout_s))
        spec = self.build_spec(ref, run_id, timeout)
        status, exit_code, outputs = "error", None, []
        t0 = time.monotonic()
        self.client.start(spec)
        try:
            res = self.client.exec(spec.name, command, timeout)
            exit_code = None if res.timed_out else res.exit_code
            if res.timed_out:
                status = "timeout"
            elif self._oom_killed(spec.name):
                status = "oom"
            else:
                status = "succeeded" if res.exit_code == 0 else "failed"
                outputs = self._collect(ref, run_id, spec.name)
        finally:
            self.client.remove(spec.name)  # kills a timed-out job, drops /work /tmp /out
        if outputs and output_schema and not _fits(outputs, output_schema):
            shutil.rmtree(self._live_root(ref) / "held" / run_id, ignore_errors=True)
            status, outputs = "output_rejected", []
        return {"status": status, "exit_code": exit_code, "duration_ms": int((time.monotonic() - t0) * 1000),
                "outputs": outputs, "image": spec.image, "container": spec.name,
                "limits": {"cpus": spec.cpus, "memory_mb": spec.memory_mb, "pids": spec.pids_limit,
                           "timeout_s": timeout, "network": "none"}}

    def sweep_stale(self, max_age_s: int) -> int:
        """Delete one-shot ground directories (and their containers) older than max_age_s: leftovers of a process
        that died between provision and destroy. Session grounds are wiped by the control plane, not here."""
        base, n = Path(self.settings.work_dir), 0
        if not base.is_dir():
            return 0
        now = time.time()
        for d in base.iterdir():
            if d.name.startswith(ONESHOT_PREFIX) and d.is_dir() and not d.is_symlink() \
                    and now - d.stat().st_mtime > max_age_s:
                self.destroy(d.name)
                n += 1
        return n

    def _oom_killed(self, name: str) -> bool:
        res = self.client.exec(name, ["cat", "/sys/fs/cgroup/memory.events",
                                      "/sys/fs/cgroup/memory/memory.oom_control"], 15)
        for line in res.stdout.decode(errors="replace").splitlines():
            k, _, v = line.partition(" ")
            if k == "oom_kill" and v.strip().isdigit() and int(v) > 0:
                return True
        return False

    def _collect(self, ref: str, run_id: str, name: str) -> list[dict]:
        s = self.settings
        res = self.client.exec(name, ["tar", "-C", "/out", "-cf", "-", "."], 120)
        if res.timed_out or res.exit_code != 0:
            raise GroundError("could not read the output directory")
        held = self._live_root(ref) / "held" / run_id
        held.mkdir(mode=0o700, parents=True)
        out, total = [], 0
        cap = s.out_tmpfs_mb * 1024 * 1024
        with tarfile.open(fileobj=io.BytesIO(res.stdout), mode="r:") as tf:
            for m in tf:
                if m.isdir():
                    continue
                if not m.isreg():
                    continue  # symlinks, hard links, devices, fifos never leave
                rel = safe_name(m.name)
                total += m.size
                if len(out) >= s.max_output_files or total > cap:
                    raise GroundError("output limits exceeded")
                f = tf.extractfile(m)
                data = f.read() if f else b""
                dest = held / rel
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, stat.S_IRUSR | stat.S_IWUSR)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                out.append({"name": rel, "sha256": _sha(data), "size": len(data)})
        return out

    def read_output(self, ref: str, run_id: str, name: str) -> bytes:
        """Bytes of a held output. The control plane calls this only for a RELEASED export."""
        if not SAFE_PART.match(run_id):
            raise GroundError("bad run id")
        path = self._live_root(ref) / "held" / run_id / safe_name(name)
        if path.is_symlink() or not path.is_file():
            raise GroundError("output not found")
        return path.read_bytes()
