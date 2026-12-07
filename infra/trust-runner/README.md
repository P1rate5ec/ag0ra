# trust-runner: reference runner for Traveling Analysis

Design reference for the machine-side half of `services/agora/modules/travelinganalysis`. It runs in the
**data owner's own workspace** (a workspace Agora provisioned, or a server the group already owns joined over the
Tailscale-style mesh), never on Agora's servers, so the data never leaves that machine.

Status: `run_package.sh` is written and passes `bash -n` and `shellcheck` (shellcheck-py). **It has never been executed
on real data or in production**, and nothing yet connects it to Agora automatically.

## What `run_package.sh` does
1. Refuses to run unless the archive's sha256 equals the hash sealed in Agora (`code_sha256` of the package).
2. Unpacks it into a temp dir, refusing absolute paths, `..`, symlinks, hardlinks and device files.
3. Runs the declared entrypoint (`python -I`, `Rscript --vanilla` or `julia --startup-file=no`) in Docker with:
   `--network none`; `--read-only` root filesystem plus a 256 MB `noexec` `/tmp`; code mounted read-only at
   `/code`; data mounted read-only at `/data`; user `65534` (nobody); `--cap-drop ALL`;
   `no-new-privileges`; `--pids-limit 256`; `--cpus`, `--memory` (swap = memory); wall-clock `timeout` with kill.
4. Treats the program's **stdout** as the result: it is cut at `--max-output-bytes + 1` while produced and rejected if
   larger. stderr is kept locally, truncated to 64 KB, and is never uploaded.
5. Writes `result.json` and `result.sha256` for the owner to inspect and upload.

The control plane then enforces the declared schema, size caps, small-cell suppression and the free-text rule, and
an owner admin approves the exact table before the requester sees it.

```
./run_package.sh --archive pkg.tar.gz --sha256 <sealed hash> --data /srv/datasets/heldout \
  --out /srv/ta-out/job1 --language python --entrypoint score.py --timeout 1800 --max-output-bytes 100000
```

## Not built / known limits
- Job pickup agent (poll Agora for approved packages, fetch the archive from the requester, post the table back) and
  signing of the run evidence by the workspace.
- Images are pulled by tag; pin by digest and pre-pull them, since the run itself has no network. Dependencies must be
  vendored in the archive or baked into an owner-approved image.
- Docker isolation is a container boundary, not a VM: for untrusted code prefer gVisor (`--runtime runsc`) or a
  throwaway microVM (Firecracker/Kata). The owner's IT should review the image and the code before approval.
- Stdout capping limits size, not meaning: a script can still encode data in allowed numbers. Human review of code and
  of the exact result is the real control. Regulated human data is out of scope for this version.
