"""Worker + job registry, with a fake clock."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agora import jobs as jobs_mod
from agora import worker
from agora.core.models import JobRun

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _jobs(calls: list):
    def good(db, now=None):
        calls.append(("good", now))
        return 3

    def bad(db):
        calls.append(("bad", None))
        raise RuntimeError("boom")

    return [jobs_mod.Job("t.good", good, 60), jobs_mod.Job("t.bad", bad, 60), jobs_mod.Job("t.gone", None, 60, missing_reason="x")]


def test_isolation_interval_and_status(db):
    calls: list = []
    js = _jobs(calls)
    assert worker.run_pass(T0, "w1", js) == {"t.good": "ok", "t.bad": "error", "t.gone": "missing"}
    good_now = next(n for k, n in calls if k == "good")  # `now` is passed when the job accepts it
    assert T0 <= good_now < T0 + timedelta(seconds=5)  # the job's real start on the pass's clock
    db.expire_all()
    assert db.get(JobRun, "t.bad").last_status == "error" and "boom" in db.get(JobRun, "t.bad").last_error
    assert db.get(JobRun, "t.good").locked_until is None
    # not due yet 30 s later, due again after the interval
    assert worker.run_pass(T0 + timedelta(seconds=30), "w1", js)["t.good"] == "skipped"
    assert worker.run_pass(T0 + timedelta(seconds=61), "w1", js)["t.good"] == "ok"


def test_lock_prevents_double_run(db):
    assert worker.claim("t.x", 60, T0, "w1") is True
    assert worker.claim("t.x", 0, T0 + timedelta(seconds=1), "w2") is False  # locked by w1
    # a crashed worker's lock expires
    assert worker.claim("t.x", 0, T0 + timedelta(seconds=worker.LOCK_SECONDS + 1), "w2") is True


def test_registry_resolves_wave1_jobs_and_tolerates_missing(monkeypatch):
    monkeypatch.setitem(jobs_mod.REGISTRY, "nope.job", ("agora.modules.does_not_exist.api:run", 60))
    by_name = {j.name: j for j in jobs_mod.all_jobs()}
    for name in ("matching.weekly_collisions", "requests.due_ratings", "notifications.process_outbox", "bots.run_due_ticks",
                 "governance.close_due_votes", "seal.upgrade_pending_proofs", "missingpiece.widen_due"):
        assert by_name[name].available, (name, by_name[name].missing_reason)
    assert not by_name["nope.job"].available


def test_convention_discovery(monkeypatch):
    import types

    fake = types.ModuleType("agora.modules.requests.jobs")
    fake.PERIODIC_JOBS = [("requests.custom", lambda db: 1, 120)]
    monkeypatch.setitem(__import__("sys").modules, "agora.modules.requests.jobs", fake)
    names = {j.name: j for j in jobs_mod.all_jobs()}
    assert names["requests.custom"].interval == 120


def test_real_pass_runs_every_registered_job_without_crashing(db):
    out = worker.run_pass(T0, "w1")
    assert out and "error" not in {v for k, v in out.items() if k in ("requests.due_ratings", "notifications.process_outbox")}


def test_run_forever_with_fake_clock(monkeypatch):
    seen: list = []
    monkeypatch.setattr(worker, "run_pass", lambda now, **kw: seen.append(now))
    clock = iter([T0, T0 + timedelta(minutes=1)])
    worker.run_forever(sleep=lambda s: None, clock=lambda: next(clock), max_passes=2)
    assert seen == [T0, T0 + timedelta(minutes=1)]


def test_every_registered_job_resolves_and_empty_db_run_has_no_errors(db):
    jobs = jobs_mod.all_jobs()
    for j in jobs:
        if j.source == "registry" and not j.available:
            # only acceptable when the module itself is absent
            assert "import failed" in j.missing_reason, (j.name, j.missing_reason)
        else:
            assert callable(j.func), j.name
    for name in ("manyhands.release_due", "favorloops.find_loops", "coldread.maintenance", "folklore.run_maintenance",
                 "outsideear.purge_expired", "frontdesk.send_due_digests", "publishing.send_reminders",
                 "ifwevanish.check_heartbeats", "anomaly.find_matches", "escrow.tick", "workspaces.tick"):
        assert name in {j.name for j in jobs}
    out = worker.run_pass(T0, "w-all")
    assert [k for k, v in out.items() if v == "error"] == []


# ---- job filter (split workers) ----
def test_patterns_groups_and_selection():
    names = ["payments.run_daily", "escrow.tick", "fieldverdict.retire_due", "workspaces.tick", "neutralground.expire_due",
             "bots.run_due_ticks", "events.relay_outbox", "paymentsx.other"]
    js = [jobs_mod.Job(n, lambda db: 0, 60) for n in names]
    pay = jobs_mod.parse_patterns("@payments")
    assert [j.name for j in jobs_mod.select_jobs(js, pay)] == names[:3]
    assert [j.name for j in jobs_mod.select_jobs(js, ["payments"])] == ["payments.run_daily"]  # not paymentsx.*
    assert [j.name for j in jobs_mod.select_jobs(js, ["escrow.tick", "workspaces.*"])] == ["escrow.tick", "workspaces.tick"]
    general = jobs_mod.select_jobs(js, [], jobs_mod.parse_patterns("@payments,@workspace @exec"))
    assert [j.name for j in general] == ["bots.run_due_ticks", "events.relay_outbox", "paymentsx.other"]
    import pytest

    with pytest.raises(ValueError):
        jobs_mod.parse_patterns("@nope")


def test_run_pass_honours_selection_and_env(db, monkeypatch):
    calls: list = []
    js = _jobs(calls)
    assert set(worker.run_pass(T0, "w1", js, worker.Selection(only=("t.good",)))) == {"t.good"}
    assert set(worker.run_pass(T0, "w1", js, worker.Selection(exclude=("t.*",)))) == set()
    monkeypatch.setenv("AGORA_WORKER_JOBS", "@payments")
    monkeypatch.setenv("AGORA_WORKER_EXCLUDE", "fieldverdict.*")
    s = worker.Selection.build()
    assert s.only == jobs_mod.JOB_GROUPS["payments"] and s.exclude == ("fieldverdict.*",)
    assert worker.Selection.build(["workspaces.*"], None).only == ("workspaces.*",)  # CLI wins over env


def test_payments_worker_runs_only_payment_jobs(db):
    out = worker.run_pass(T0, "pay", selection=worker.Selection(only=jobs_mod.JOB_GROUPS["payments"]))
    assert set(out) == {"payments.run_daily", "payments.process_webhook_inbox", "escrow.tick", "fieldverdict.retire_due"}


def test_main_refuses_empty_selection_and_lists(monkeypatch, capsys):
    import pytest

    with pytest.raises(SystemExit, match="no job matches"):
        worker.main(["--only", "nosuch.*", "--list"])
    worker.main(["--only", "@exec", "--list"])
    listed = capsys.readouterr().out.split()
    assert "neutralground.expire_due" in listed and all(n.startswith("neutralground.") for n in listed)


def test_start_check_is_feature_aware(monkeypatch):
    from agora.core.config import Settings

    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "all")  # every module running (core.release): all fakes matter
    monkeypatch.setenv("AGORA_PAYMENTS_ACTIVATED", "1")

    base = {"env": "production", "dev_auth": False, "secrets_key": "k", "internal_webhook_secret": "real", "key_dir": "/k",
            "database_url": "postgresql://x/y"}
    s = Settings(**base)  # everything on fakes
    every = " ".join(worker.start_problems(s, ["bots.run_due_ticks", "payments.run_daily"], only_mode=False))
    assert "payments_card" in every and "llm" in every
    general = " ".join(worker.start_problems(s, ["bots.run_due_ticks", "events.relay_outbox"], only_mode=False))
    assert "payments_card" not in general and "escrow_card" not in general and "neutralground" not in general
    assert "llm" in general  # the general worker still needs the LLM, chat and feed
    pay = " ".join(worker.start_problems(s, ["payments.run_daily", "escrow.tick"], only_mode=True))
    assert "payments_card" in pay and "escrow_chain" in pay and "llm" not in pay and "workspace_mesh" not in pay
    ok = Settings(**{**base, "payments_card_provider": "stripe", "payments_stripe_secret_key": "sk",
                     "payments_crypto_provider": "btcpay", "payments_btcpay_url": "u", "payments_btcpay_api_key": "k",
                     "payments_btcpay_store_id": "s",
                     # process-wide production checks (public URLs, push, seals) are not feature-scoped
                     "public_base_url": "https://api.agora.example", "oidc_issuer": "https://id.agora.example/realms/agora",
                     "push_disabled": True, "seal_allow_self_attested": True, "jitsi_base_url": "https://meet.agora.example"})
    assert worker.start_problems(ok, ["payments.run_daily"], only_mode=True) == []


def test_main_installs_log_redaction(monkeypatch, capsys):
    from agora.core import http

    calls: list[int] = []
    monkeypatch.setattr(http, "install_log_redaction", lambda: calls.append(1))
    worker.main(["--only", "@exec", "--list"])
    assert calls == [1]
