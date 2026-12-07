#!/usr/bin/env bash
# Run a House Exam against a local model endpoint with egress limited to that endpoint. See README.md.
set -euo pipefail
ITEMS="" ENDPOINT="" MODEL="" CANARY="" OUT="results.json" LOCK=1 DRY=0 STYLE="openai" JUDGE=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --items) ITEMS="$2"; shift 2;; --endpoint) ENDPOINT="$2"; shift 2;; --model) MODEL="$2"; shift 2;;
    --canary) CANARY="$2"; shift 2;; --out) OUT="$2"; shift 2;; --style) STYLE="$2"; shift 2;;
    --judge-model) JUDGE="$2"; shift 2;; --no-lock-egress) LOCK=0; shift;; --dry-run) DRY=1; shift;;
    *) echo "unknown arg $1" >&2; exit 2;;
  esac
done
[[ -n "$ITEMS" && -n "$ENDPOINT" && -n "$MODEL" ]] || { echo "need --items --endpoint --model" >&2; exit 2; }

HOSTPORT="${ENDPOINT#*://}"; HOSTPORT="${HOSTPORT%%/*}"
HOST="${HOSTPORT%%:*}"; PORT="${HOSTPORT##*:}"; [[ "$PORT" == "$HOST" ]] && PORT=80
IP="$(getent ahostsv4 "$HOST" | awk 'NR==1{print $1}')"; IP="${IP:-$HOST}"

RULES="table inet agora_exam {
  chain out { type filter hook output priority 0; policy drop;
    oif lo accept
    ct state established,related accept
    ip daddr $IP tcp dport $PORT accept
  }
}"

cleanup() { [[ $LOCK -eq 1 && $DRY -eq 0 ]] && nft delete table inet agora_exam 2>/dev/null || true; }
if [[ $LOCK -eq 1 ]]; then
  if [[ $DRY -eq 1 ]]; then echo "$RULES"; exit 0; fi
  trap cleanup EXIT
  echo "$RULES" | nft -f -
fi

python3 - "$ITEMS" "$ENDPOINT" "$MODEL" "$CANARY" "$OUT" "$STYLE" "$JUDGE" <<'PY'
import json, re, sys, urllib.request
items_path, endpoint, model, canary, out, style, judge = sys.argv[1:8]
items = json.load(open(items_path))
SYSTEM = "You are sitting a private exam. Give the final answer on the last line."

def ask(q, m=model):
    if style == "anthropic":
        body = {"model": m, "max_tokens": 1024, "system": SYSTEM, "messages": [{"role": "user", "content": q}]}
        req = urllib.request.Request(endpoint.rstrip("/") + "/v1/messages", json.dumps(body).encode(),
                                     {"content-type": "application/json", "anthropic-version": "2023-06-01"})
        return "".join(b.get("text", "") for b in json.load(urllib.request.urlopen(req, timeout=300))["content"])
    body = {"model": m, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}]}
    req = urllib.request.Request(endpoint.rstrip("/") + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"content-type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=300))["choices"][0]["message"]["content"]

def norm(s): return " ".join(s.strip().lower().split()).strip(".")
results, leak = [], False
for it in items:
    q = it["question"] + (f"\n\n[{canary}]" if canary else "")
    a = ask(q)
    leak = leak or bool(canary and canary in a)
    if it["kind"] == "exact":
        s, how = float(norm(a) == norm(it["reference"])), "exact"
    elif it["kind"] == "numeric":
        nums = re.findall(r"-?\d+(?:\.\d+)?", a.replace(",", ""))
        want, tol = float(it["reference"]), float(it.get("tolerance") or 0)
        allowed = abs(want) * tol if it.get("relative") else tol
        s, how = float(bool(nums) and abs(float(nums[-1]) - want) <= allowed), "numeric"
    elif judge:
        j = ask(f"Grade the ANSWER against REFERENCE and RUBRIC. Reply 'SCORE: x' (0..1).\nREFERENCE: {it['reference']}\n"
                f"RUBRIC: {it.get('rubric','')}\nANSWER: {a}", judge)
        m = re.search(r"SCORE:\s*([01](?:\.\d+)?)", j); s, how = (float(m.group(1)) if m else 0.0), "local_judge"
    else:
        s, how = 0.0, "needs_judge"
    results.append({"item_id": it["id"], "score": s, "graded_by": how})
json.dump({"model": model, "canary_leak": leak, "results": results}, open(out, "w"), indent=1)
print(f"wrote {out}: {len(results)} items, canary_leak={leak}")
PY
