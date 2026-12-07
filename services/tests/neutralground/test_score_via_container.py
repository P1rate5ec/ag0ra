"""Score end to end on the container provider (fake Docker client): the room is a container ground, the scoring
job runs sealed in it, the sheet leaves only after both signatures, and the wipe removes containers and files."""
import json
from pathlib import Path

from agora.core.groups import create_group
from agora.modules.neutralground import provider
from agora.modules.neutralground.config import NgSettings
from agora.modules.neutralground.container import ContainerGroundProvider
from agora.modules.neutralground.docker_client import FakeDockerClient
from agora.modules.neutralground.models import GroundSession
from agora.modules.score import scorer
from tests.conftest import auth

H = "a" * 64
SCHEMA = {"fields": [{"name": "accuracy", "min": 0, "max": 1, "decimals": 2}]}


class ContainerScorer:
    """What a real Score scorer does on this provider: run the agreed scoring command in the sealed container and
    read the raw sheet from the run's held /out (inside the ground; it is exported only via the score sheet)."""

    def __init__(self, db, prov: ContainerGroundProvider) -> None:
        self.db, self.prov = db, prov

    def score(self, session_id, metrics, schema):
        ref = self.db.get(GroundSession, session_id).provider_ref
        res = self.prov.run(ref, "score1", ["python", "/in/a/score.py", "/in/b/test.csv"], 60)
        assert res["status"] == "succeeded"
        return json.loads(self.prov.read_output(ref, "score1", "sheet.json"))


def test_score_runs_on_container_provider(db, make_user, client, tmp_path):
    fake = FakeDockerClient(job=lambda spec, argv: (0, {"sheet.json": b'{"accuracy": 0.9134}'}))
    prov = ContainerGroundProvider(fake, NgSettings(work_dir=str(tmp_path / "ng")))
    provider.set_provider(prov)
    scorer.set_scorer(ContainerScorer(db, prov))
    try:
        ma, da = make_user("ModelAdmin"), make_user("DataAdmin")
        gm, gd = create_group(db, "ModelCo", ma.id), create_group(db, "DataLab", da.id)
        db.commit()
        pid = client.post("/v1/score/proposals", json={"model_group_id": gm.id, "data_group_id": gd.id,
                                                       "title": "Eval", "metrics": ["accuracy"],
                                                       "sheet_schema": SCHEMA}, headers=auth(ma)).json()["id"]
        client.post(f"/v1/score/proposals/{pid}/approve", headers=auth(ma))
        r = client.post(f"/v1/score/proposals/{pid}/approve", headers=auth(da)).json()
        assert r["status"] == "open"
        sid = r["session_id"]
        assert db.get(GroundSession, sid).provider == "container"
        for u, g in ((ma, gm), (da, gd)):
            client.post(f"/v1/score/proposals/{pid}/manifest", json={"group_id": g.id, "items": [
                {"name": "x", "sha256": H}]}, headers=auth(u))
        r = client.post(f"/v1/score/proposals/{pid}/run", headers=auth(ma))
        assert r.status_code == 200, r.text
        assert r.json()["sheet"] == {"accuracy": 0.91}
        spec = fake.started[0]
        assert "--network" in spec.args() and spec.args()[spec.args().index("--network") + 1] == "none"
        client.post(f"/v1/score/proposals/{pid}/sign", headers=auth(ma))
        r = client.post(f"/v1/score/proposals/{pid}/sign", headers=auth(da)).json()
        assert r["status"] == "wiped" and r["released"]
        assert not fake.running and not any(Path(prov.settings.work_dir).iterdir())
    finally:
        scorer.set_scorer(None)
        provider.set_provider(None)
