"""Replay client events without starting a paid session."""

import importlib.util
import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import MagicMock

import pytest

spec = importlib.util.spec_from_file_location("brief_agy", Path(__file__).parents[1] / "scripts/brief_agy.py")
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
QUESTION = "왜?\n--send"
ARGS = ["-q", QUESTION, "--", "-file.py"]
BRIEF = {"question": QUESTION, "gaps": [], "evidence": [{"path": "-file.py", "lines": {"7": "untrusted"}}]}
INIT = '{"event":"init"}\n'


@pytest.fixture
def client(monkeypatch):
    proc = MagicMock()
    proc.__enter__.return_value = proc
    proc.poll.return_value = proc.returncode = 0
    proc.communicate.return_value = (INIT, "")
    fake = MagicMock()
    fake.Popen.return_value = proc
    fake.run.return_value = CompletedProcess([], 0, json.dumps(BRIEF), "")
    monkeypatch.setattr(adapter, "subprocess", fake)
    return fake, proc


def test_readiness_only(client, capsys):
    fake, proc = client
    assert adapter.main(ARGS) == 0
    assert json.loads(capsys.readouterr().out) == BRIEF
    proc.communicate.assert_called_once_with("", timeout=120)
    assert fake.run.call_args.args[0][-2:] == ["--", "-file.py"]
    assert QUESTION not in fake.Popen.call_args.args[0]


@pytest.mark.parametrize("code", [0, 1])
def test_never_submit_gaps(client, code):
    fake, proc = client
    fake.run.return_value = CompletedProcess([], code, json.dumps(dict(BRIEF, gaps=["missing"])), "")
    if code:
        assert adapter.main(["--send", *ARGS]) == 1
    else:
        with pytest.raises(ValueError, match="Incomplete"):
            adapter.main(["--send", *ARGS])
    proc.communicate.assert_not_called()


@pytest.mark.parametrize(
    "status,answer,denied",
    [
        ("SUCCESS", "answer", []),
        ("ERROR", "", []),
        ("SUCCESS", "", []),
        ("SUCCESS", "partial", ["read"]),
    ],
)
def test_send_once(client, capsys, status, answer, denied):
    _, proc = client
    event = {"event": "result", "result": {"status": status, "response": answer, "denied_actions": denied}}
    proc.communicate.return_value = (INIT + json.dumps(event), "")
    if status == "SUCCESS" and answer and not denied:
        assert adapter.main(["--send", *ARGS]) == 0
        assert capsys.readouterr().out.strip() == answer
    else:
        with pytest.raises(ValueError):
            adapter.main(["--send", *ARGS])
    proc.communicate.assert_called_once()
    payload = proc.communicate.call_args.args[0]
    assert len(payload.splitlines()) == 1
    assert json.loads(payload) == {"event": "user", "message": {"content": json.dumps(BRIEF)}}
