# ftlabs: Agora fine-tuning labs

Field-specific labs (for example "Structural biology lab") where Agora's own expert team works with a group to
fine-tune or adapt a model for its field. It records the engagement, the data descriptors, consent and
licences, cards, evaluation history and hand-over, and submits job specs to a `TrainingBackend`. The default backend is a
fake that never trains; a **real backend** (`training_torch.TorchTrainingBackend`) exists behind an optional extra.

## Entities
- **Lab**: field, name, capacity (max engagements in `scoped|agreed|training`). Created by Agora admins.
- **Staff**: Agora experts attached to a lab. Staff actions need the platform role `ftlab_staff` (or admin) AND a
  staff row for that lab.
- **Engagement**: group, goal, base model, `training_location` (`group_workspace` default so data does not leave
  it, or `agora_managed`), milestones, **acceptance = House Exam exam id + pass threshold agreed up front**, price.
  States: `requested -> scoped (staff) -> agreed (human group admin) -> training (job submitted) -> accepted
  (House Exam run >= threshold) -> handed_over`.
- **Data sources**: descriptors only (whitelisted keys: name, kind, format, size, records, location, collected,
  contains_personal_data, notes), licence, and a consent/rights record (who, basis, when). A training job is refused
  until at least one source with consent exists.
- **Cards**: versioned dataset and model cards (free JSON) by staff or members.
- **Evaluation history**: links to `houseexam` runs (`houseexam.api.get_run`), must be the group's run on the
  agreed exam; pass when score >= threshold.
- **Price**: sandbox `escrow` deal on agreement (buyer = group, seller = lead expert, milestone condition
  `score_threshold`); passing evals call `escrow.api.record_score`. Agora never holds funds.
- **Hand-over**: weights sha256; `ipregistry.api.create_title(item_kind="model", group_id=...)` so ownership follows
  the group's rulebook; each data source becomes a `derived_from` edge with its licence and consent ref (feeds
  Clean Title). Falls back to "group owns 100%" if the IP system is unavailable.

## Job spec (`training.py`)
`{method: lora|qlora|full, base_model, params_b, train_tokens_m, epochs, learning_rate, batch_size, max_seq_len,
gpu: a100-80g|h100-80g|l40s, gpus, lora_rank?, lora_alpha?}`. Compute estimate: FLOPs ~ 6*N*T (full) or 4*N*T
(LoRA/QLoRA), at 35% utilisation of the GPU's dense bf16 peak: order of magnitude only.

## Real training (`training_torch.py`, `storage.py`)
`pip install -e '.[training]'` (torch, transformers, peft). Not needed for the default install or the tests; torch is only
imported inside functions. `TorchTrainingBackend(store, datasets)` runs `run_job(spec, train, held_out, store, ref)`
synchronously: builds the base model, wraps it with PEFT LoRA (`lora`) or trains all weights (`full`), runs `max_steps`
AdamW steps in a plain PyTorch loop, evaluates held-out loss before and after, and writes `adapter_model.safetensors`
(or `model.safetensors`), `adapter_config.json`, `tokenizer.json`, `spec.json`, `metrics.json` through an `ArtifactStore`
(`LocalArtifactStore` now; same interface for object storage later). `submit_job` stores `status`, `metrics`, artifact
URIs and `weights_sha256` on the job (`ftlabs_jobs.result`), which feeds the hand-over hash. `qlora` is refused (needs
bitsandbytes + GPU). Spec additions: `max_steps`, `seed`.
- **Selection**: `AGORA_FTLABS_BACKEND=fake` (default) | `torch` with `AGORA_FTLABS_ARTIFACT_DIR` (LocalArtifactStore) and
  `AGORA_FTLABS_DATASET_DIR` (`<dir>/<training_location>/train.txt` + `held_out.txt`, one example per line, staged by
  staff on the training host). Production refuses `fake` unless `ftlabs` is in `AGORA_ALLOW_FAKE_PROVIDERS`.
- **Proven**: offline `tiny-gpt2` (2-layer GPT-2, random weights from a config, character-level tokenizer built from the
  training text): LoRA and full fine-tunes for 20-25 CPU steps, loss falls, eval improves, artifacts stored. Run:
  `AGORA_LIVE_TRAINING=1 .venv/bin/pytest tests/ftlabs/test_training_live.py` (skipped otherwise).
- **Not proven**: a real pretrained base model (Hugging Face downloads were blocked here, so only `tiny-gpt2` is wired;
  `from_pretrained` needs a tokenizer adapter and Hub or local weights), GPU runs, multi-GPU, QLoRA, quality of results.
- Needs a human: GPU compute and budget, lab staff, the service agreement/contracts, choice and licence of base models.

## Routes (`/v1/ftlabs`)
`GET|POST /labs`, `POST /labs/{id}/staff` (admin), `POST /labs/{id}/engagements` (group member),
`GET /engagements`, `GET /engagements/{id}`, `POST /engagements/{id}/scope|agree|sources|cards|jobs|evals|handover`.
Non-participants get 404.

## api.py
`engagement_summary(db, engagement_id) -> dict | None`, `validate_spec(spec) -> dict`, `estimate(spec) -> dict`,
`export_user_data(db, user_id)`, `delete_user_data(db, user_id)`.

## Events
Publishes `ftlabs.requested`, `ftlabs.agreed`, `ftlabs.evaluated` {engagement_id, run_id, passed},
`ftlabs.handed_over`. Consumes `user.deleted`.

## Stubbed
Running the real backend on the group's workspace over the mesh or on managed GPUs; async jobs/queue; staff scheduling;
contracts for expert services (see NEEDS_HUMAN).
