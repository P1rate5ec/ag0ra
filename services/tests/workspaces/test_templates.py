import os
import re

import pytest
import yaml

from agora.modules.workspaces import keys
from agora.modules.workspaces.templates import TEMPLATES, render_cloud_init

SECRET_PATTERNS = [r"PRIVATE KEY", r"AGE-SECRET-KEY", r"password\s*[:=]\s*(?!\$\()\S{6,}", r"luks_passphrase=(?!\$\()\S"]


@pytest.mark.parametrize("template", list(TEMPLATES))
@pytest.mark.parametrize("rules", [[], ["malware_scan", "strip_metadata", "redact_personal_data"]])
def test_renders_valid_yaml_without_secrets(template, rules):
    rcp = keys.to_age_recipient(os.urandom(32))
    out = render_cloud_init(workspace_id="abcdef123456789", template=template, hostname="ws-x.example.org",
                            recipients=[rcp], upload_rules=rules)
    assert out.startswith("#cloud-config\n")
    doc = yaml.safe_load(out)
    files = {f["path"]: f["content"] for f in doc["write_files"]}
    assert rcp in files["/etc/agora/recipients.txt"]
    compose = yaml.safe_load(files["/opt/agora/docker-compose.yml"])
    assert "caddy" in compose["services"]
    assert "luksFormat" in files["/usr/local/sbin/agora-setup"]
    assert "age -r" in files["/usr/local/sbin/agora-export"]
    assert "ufw" in str(doc["runcmd"]) and "unattended-upgrades" in doc["packages"]
    assert ("clamav-daemon" in doc["packages"]) == ("malware_scan" in rules)
    for pat in SECRET_PATTERNS:
        assert not re.search(pat, out, re.IGNORECASE), pat
    assert "@@{" not in out


def test_template_services():
    def compose(t):
        out = render_cloud_init(workspace_id="w1", template=t, hostname="h.example", recipients=["age1x"],
                                upload_rules=[])
        files = {f["path"]: f["content"] for f in yaml.safe_load(out)["write_files"]}
        return set(yaml.safe_load(files["/opt/agora/docker-compose.yml"])["services"])

    assert {"nextcloud", "jupyterhub", "code-server"} <= compose("mix")
    assert "forgejo" in compose("lab-git")
    assert "texlive" in compose("lab-latex")


def test_rejects_unknown():
    with pytest.raises(ValueError):
        render_cloud_init(workspace_id="w", template="nope", hostname="h", recipients=["a"], upload_rules=[])
    with pytest.raises(ValueError):
        render_cloud_init(workspace_id="w", template="files", hostname="h", recipients=["a"], upload_rules=["x"])
