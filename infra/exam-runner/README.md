# exam-runner: run a House Exam on your group's own server

Runs approved House Exam items against a **local** model endpoint (vLLM, llama.cpp server, Ollama's
OpenAI-compatible API, or an Anthropic-compatible gateway) on a server the group owns, with outbound network
traffic limited to that endpoint. Items never go to a provider the group has not approved.

## Use
1. Download the approved items onto the server: `GET /v1/houseexam/exams/{id}/runner-bundle` returns
   `{exam_id, canary, items: [{id, kind, question, reference, rubric, tolerance, relative}]}`; save `items` as
   `items.json` and note the canary.
2. Start your model server on the same host or LAN, e.g. `http://127.0.0.1:8000`.
3. Run (as root for the egress rules, inside a throwaway container or VM if you can):

       sudo ./run_exam.sh --items items.json --endpoint http://127.0.0.1:8000 --model my-model \
            --canary AGORA-CANARY-xxxx --out results.json

   `--lock-egress` (default on) installs nftables rules in a dedicated table that drop all output except
   loopback and the endpoint host:port, runs the exam, then deletes the table.
4. Upload `results.json` (per-item scores only, no item text) with
   `POST /v1/houseexam/exams/{id}/runner-results` `{model_label, canary_leak, results}`, or keep it local.

`--dry-run` prints the nftables rules without applying them. Rubric items are marked `needs_judge` and
graded later by the group (or by a local judge model with `--judge-model`).

## What this is not
Not a sandbox for hostile models: it limits network egress only. Use a VM for stronger isolation.
