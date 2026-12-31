import json
import tomllib
from pathlib import Path

import pytest

from neutrino2_kit import cli
from neutrino2_kit import setup_clients as clients


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for name in ("NEUTRINO2_CODEX_HOME", "PRIMARY_CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("client", clients.CLIENTS)
def test_print(client, tmp_path, capsys):
    assert cli.main(["setup", client]) == 0
    default = capsys.readouterr().out
    assert cli.main(["setup", client, "--print"]) == 0
    assert default == capsys.readouterr().out
    toml = client.startswith("codex")
    parsed = (tomllib.loads if toml else json.loads)(default)
    if client == "codex-isolated":
        assert parsed["agents"]["enabled"] is False
        assert Path(parsed["model_catalog_json"]).is_file()
        assert "mcp_servers" not in parsed
    else:
        example = Path("examples") / (client + (".toml" if toml else ".json"))
        assert default == example.read_text(encoding="utf-8")
        assert "neutrino2-mcp" in default
    if client not in clients.WRITABLE:
        with pytest.raises(SystemExit):
            cli.main(["setup", client, "--write"])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("client", clients.WRITABLE)
def test_merge(client):
    path = clients.config_path(client)
    path.parent.mkdir(parents=True, exist_ok=True)
    toml = client.startswith("codex")
    key = "mcp_servers" if toml else "mcpServers"
    original = (
        '# keep\n[mcp_servers.other]\ncommand="keep"\n'
        if toml
        else '{"mcpServers":{"other":{"command":"keep"}}}'
    )
    path.write_text(original, encoding="utf-8")
    cli.main(["setup", client, "--write"])
    first = path.read_bytes()
    parsed = (tomllib.loads if toml else json.loads)(first.decode())
    assert parsed[key]["other"]["command"] == "keep"
    if toml:
        assert b"# keep" in first
    if client == "codex-isolated":
        assert parsed["model"] == "neutrino-2"
    else:
        assert parsed[key][clients.NAME]["command"] == "neutrino2-mcp"
    cli.main(["setup", client, "--write"])
    assert first == path.read_bytes()
    assert [p.read_text() for p in path.parent.glob(path.name + ".bak-*")] == [original]


def test_invalid_config():
    path = clients.config_path("claude")
    path.write_text("{")
    with pytest.raises(SystemExit):
        cli.main(["setup", "claude", "--write"])
    assert path.read_text() == "{"
