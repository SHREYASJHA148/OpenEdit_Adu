import json
import os
from pathlib import Path

import pytest

from openedit.cli import main
from openedit.diagnostics import doctor as tools


@pytest.fixture
def capabilities(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "find_binary", lambda name: name)

    def run(binary: str, option: str) -> str:
        if option == "-version":
            return f"{binary} version test-build\nconfiguration: --enable-gpl"
        category = option[1:]
        header = "Filters:" if category == "filters" else "Encoders:"
        prefix = "T.C" if category == "filters" else "V....D"
        return (
            header
            + "\n"
            + "\n".join(f" {prefix} {name} description" for name in tools.REQUIRED[category])
        )

    monkeypatch.setattr(tools, "_run", run)


@pytest.mark.parametrize("args", [("--json", "doctor"), ("doctor", "--json")])
def test_contract(args, capabilities, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(args) == 0
    out, err = capsys.readouterr()
    assert err == ""
    result = json.loads(out)
    assert result["ok"] is True
    assert result["command"] == "doctor"
    assert result["request_id"].startswith("req-")
    assert result["artifacts"] == result["warnings"] == []
    assert result["state"] == {}
    assert result["data"]["versions"]["ffmpeg"] == "test-build"


@pytest.mark.parametrize("name", ["ffmpeg", "ffprobe"])
def test_missing_tool(name, monkeypatch, capsys) -> None:
    monkeypatch.setattr(tools, "find_binary", lambda tool: None if tool == name else tool)
    assert main(["doctor", "--json"]) == 4
    result = json.loads(capsys.readouterr().out)
    assert result["error"]["code"] == "E_CAPABILITY_MISSING"
    assert result["error"]["details"] == {"missing": [name]}


def test_version_malformed(capabilities, monkeypatch, capsys) -> None:
    monkeypatch.setattr(tools, "_run", lambda *_: "unexpected response")
    assert main(["doctor", "--json"]) == 4
    assert json.loads(capsys.readouterr().out)["error"]["details"] == {"tool": "ffmpeg"}


def test_build_missing_filters(capabilities, monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        tools, "_capabilities", lambda _, category: tools.REQUIRED[category] - {"ass"}
    )
    assert main(["doctor", "--json"]) == 4
    assert json.loads(capsys.readouterr().out)["error"]["details"]["missing"] == {
        "filters": ["ass"]
    }


def test_usage_error_is_json_and_redacted(capsys) -> None:
    assert main(["doctor", "--bad=" + str(Path.cwd()), "--json"]) == 2
    out, err = capsys.readouterr()
    assert err == ""
    assert json.loads(out)["error"]["code"] == "E_USAGE"
    assert str(Path.cwd()) not in out


def test_tool_discovery_requires_absolute_path_entries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    executable = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    directory = tmp_path / "tools"
    directory.mkdir()
    for path in (tmp_path / executable, directory / executable):
        path.touch()
        path.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([".", "tools", ""]))
    assert tools.find_binary("ffmpeg") is None
    monkeypatch.setenv("PATH", str(directory))
    assert tools.find_binary("ffmpeg") == str(directory / executable)
