"""Small Docker client used by the container provider, plus a fake for tests (no daemon, no network).

`DockerCLIClient` shells out to the `docker` CLI with argument lists (never a shell string), so no workload text
is ever interpreted by a host shell. Only the calls the provider needs exist.
"""
from __future__ import annotations

import io
import subprocess
import tarfile
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Mount:
    host_path: str
    target: str
    read_only: bool = True


@dataclass
class ContainerSpec:
    """Everything needed to start one sealed container. `args()` is the hardened `docker run` argument list."""

    name: str
    image: str
    keeper: list[str]  # long-lived PID 1 (e.g. ["sleep", "400"]); the job runs via exec
    user: str
    cpus: float
    memory_mb: int
    pids_limit: int
    nofile_limit: int
    tmpfs: dict[str, str]  # target -> mount options
    mounts: list[Mount] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    workdir: str = "/work"

    def args(self) -> list[str]:
        out = ["run", "-d", "--name", self.name, "--pull", "never",
               "--network", "none", "--read-only", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges", "--user", self.user, "--ipc", "none",
               "--cpus", str(self.cpus), "--memory", f"{self.memory_mb}m", "--memory-swap", f"{self.memory_mb}m",
               "--pids-limit", str(self.pids_limit),
               "--ulimit", f"nofile={self.nofile_limit}:{self.nofile_limit}", "--ulimit", "core=0",
               "--workdir", self.workdir, "--entrypoint", self.keeper[0]]
        for target, opts in self.tmpfs.items():
            out += ["--tmpfs", f"{target}:{opts}"]
        for m in self.mounts:
            ro = ",readonly" if m.read_only else ""
            out += ["--mount", f"type=bind,source={m.host_path},target={m.target}{ro}"]
        for k, v in self.env.items():
            out += ["--env", f"{k}={v}"]
        for k, v in self.labels.items():
            out += ["--label", f"{k}={v}"]
        out.append(self.image)
        out += self.keeper[1:]
        return out


@dataclass
class ExecResult:
    exit_code: int
    stdout: bytes = b""
    timed_out: bool = False


class DockerError(RuntimeError):
    pass


class DockerClient(Protocol):
    def ensure_image(self, image: str, pull: bool) -> str:
        """Make sure the image is local; return its content id (sha256:...)."""
        ...

    def start(self, spec: ContainerSpec) -> None: ...

    def exec(self, name: str, argv: list[str], timeout_s: float) -> ExecResult: ...

    def remove(self, name: str) -> None:
        """Force-remove (kills every process, drops its tmpfs)."""
        ...

    def remove_labeled(self, label: str) -> list[str]:
        """Force-remove every container carrying `label` (k=v). Returns their names."""
        ...


@dataclass
class DockerCLIClient:
    docker_bin: str = "docker"

    def _run(self, args: list[str], timeout_s: float = 120, check: bool = True) -> subprocess.CompletedProcess:
        try:
            p = subprocess.run([self.docker_bin, *args], capture_output=True, timeout=timeout_s, check=False)
        except FileNotFoundError as exc:
            raise DockerError("docker CLI not found") from exc
        if check and p.returncode != 0:
            raise DockerError(f"docker {args[0]} failed: {p.stderr.decode(errors='replace')[-300:]}")
        return p

    def ensure_image(self, image: str, pull: bool) -> str:
        p = self._run(["image", "inspect", "--format", "{{.Id}}", image], check=False)
        if p.returncode != 0:
            if not pull:
                raise DockerError(f"image {image} is not present and pulling is off")
            self._run(["pull", "--quiet", image], timeout_s=600)
            p = self._run(["image", "inspect", "--format", "{{.Id}}", image])
        return p.stdout.decode().strip()

    def start(self, spec: ContainerSpec) -> None:
        self._run(spec.args())

    def exec(self, name: str, argv: list[str], timeout_s: float) -> ExecResult:
        try:
            p = subprocess.run([self.docker_bin, "exec", name, *argv], capture_output=True, timeout=timeout_s,
                               check=False)
        except subprocess.TimeoutExpired:
            # The exec'd process keeps running inside the container until the caller removes the container.
            return ExecResult(exit_code=-1, timed_out=True)
        return ExecResult(exit_code=p.returncode, stdout=p.stdout)

    def remove(self, name: str) -> None:
        self._run(["rm", "-f", "-v", name], check=False)

    def remove_labeled(self, label: str) -> list[str]:
        p = self._run(["ps", "-a", "--filter", f"label={label}", "--format", "{{.Names}}"], check=False)
        names = [n for n in p.stdout.decode().split() if n]
        for n in names:
            self.remove(n)
        return names

    def available(self) -> bool:
        try:
            return self._run(["info", "--format", "{{.ServerVersion}}"], timeout_s=15, check=False).returncode == 0
        except (DockerError, subprocess.TimeoutExpired):
            return False


def tar_of(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(f"./{name}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


JobFn = Callable[[ContainerSpec, list[str]], tuple[int, dict[str, bytes]]]


@dataclass
class FakeDockerClient:
    """Records every spec and exec. The job's behaviour is `job(spec, argv) -> (exit_code, outputs)`;
    `timeout` / `oom` simulate a killed job. Outputs come back through the same tar path as the real client."""

    job: JobFn | None = None
    timeout: bool = False
    oom: bool = False
    fail_start: bool = False
    images: dict[str, str] = field(default_factory=dict)
    started: list[ContainerSpec] = field(default_factory=list)
    execs: list[tuple[str, list[str]]] = field(default_factory=list)
    running: dict[str, ContainerSpec] = field(default_factory=dict)
    _outputs: dict[str, dict[str, bytes]] = field(default_factory=dict)

    def ensure_image(self, image: str, pull: bool) -> str:
        return self.images.setdefault(image, "sha256:" + "f" * 64)

    def start(self, spec: ContainerSpec) -> None:
        if self.fail_start:
            raise DockerError("fake: start failed")
        self.started.append(spec)
        self.running[spec.name] = spec

    def exec(self, name: str, argv: list[str], timeout_s: float) -> ExecResult:
        self.execs.append((name, list(argv)))
        spec = self.running[name]
        if argv[:2] == ["tar", "-C"]:
            return ExecResult(0, tar_of(self._outputs.get(name, {})))
        if argv[0] == "cat" and any("memory" in a for a in argv):
            return ExecResult(0, f"oom_kill {1 if self.oom else 0}\n".encode())
        if self.timeout:
            return ExecResult(-1, timed_out=True)
        if self.oom:
            return ExecResult(137)
        code, outputs = self.job(spec, argv) if self.job else (0, {})
        self._outputs[name] = outputs
        return ExecResult(code)

    def remove(self, name: str) -> None:
        self.running.pop(name, None)
        self._outputs.pop(name, None)

    def remove_labeled(self, label: str) -> list[str]:
        k, _, v = label.partition("=")
        names = [n for n, s in self.running.items() if s.labels.get(k) == v]
        for n in names:
            self.remove(n)
        return names

    def available(self) -> bool:
        return True
