"""Tests for launch orchestration (pic/launch.py)."""

import os
import signal
import subprocess
import sys

import pytest

import pic.cli as cli
from pic.backends.base import Backend
from pic.config import Config, load_config
from pic.launch import config_project_dir, launch
from pic.spec import RuntimeSpec


def test_config_project_dir_defaults_to_cwd(tmp_path, monkeypatch):
    """A bare `pic` inside a project reads that project's .pic/config.toml."""
    monkeypatch.chdir(tmp_path)
    assert config_project_dir(cli.Parsed(), {}) == str(tmp_path)


def test_config_project_dir_explicit_arg():
    assert config_project_dir(cli.Parsed(project_dir="/p"), {}) == "/p"


def test_config_project_dir_no_project_flag(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert config_project_dir(cli.Parsed(no_project=True), {}) is None


def test_config_project_dir_no_project_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert config_project_dir(cli.Parsed(), {"PIC_NO_PROJECT": "1"}) is None


def test_bare_pic_reads_cwd_pic_toml(tmp_path, monkeypatch):
    dot = tmp_path / ".pic"
    dot.mkdir()
    (dot / "config.toml").write_text('[pic]\ncommand = "bash"\n')
    monkeypatch.chdir(tmp_path)
    project_dir = config_project_dir(cli.Parsed(), {"HOME": "/h"})
    cfg = load_config(project_dir, env={"HOME": "/h"})
    assert cfg.command == "bash"


class _FakeBackend(Backend):
    name = "fake"

    def __init__(self, argv):
        self._argv = argv
        self.seen_spec = None
        self.seen_env = None

    def available(self):
        return True

    def project_env(self, workspace, config):
        return None

    def validate(self, spec, config, env):
        pass

    def build_argv(self, spec, config, env):
        self.seen_spec = spec
        self.seen_env = dict(env)
        return list(self._argv)


def test_launch_without_osc7577_token_execs_directly(tmp_path, monkeypatch):
    spec = RuntimeSpec(
        workspace=tmp_path,
        shares=[tmp_path],
        preserves=[],
        runtime=None,
        project=None,
        command=["pi"],
    )
    backend = _FakeBackend(["/bin/true", "--flag"])
    calls = []
    monkeypatch.setattr("shutil.which", lambda cmd: cmd)
    monkeypatch.setattr(os, "execv", lambda binary, argv: calls.append((binary, argv)))

    launch(backend, spec, Config(), env={"PATH": "/bin"})

    assert calls == [("/bin/true", ["/bin/true", "--flag"])]
    assert "^PIC_OSC7577_TOKEN$" not in backend.seen_spec.preserves
    assert "^PIC_HOST_PID$" not in backend.seen_spec.preserves


def test_launch_with_osc7577_token_bridges_and_waits(tmp_path, monkeypatch):
    """When OSC7577_TOKEN is present, pic stays alive as the host owner
    process, passes PIC_OSC7577_TOKEN + PIC_HOST_PID to the child, strips
    OSC7577_TOKEN from the child env, and exits with the child's status."""
    spec = RuntimeSpec(
        workspace=tmp_path,
        shares=[tmp_path],
        preserves=[],
        runtime=None,
        project=None,
        command=["pi"],
    )
    backend = _FakeBackend([
        sys.executable,
        "-c",
        (
            "import os, sys; "
            "assert 'OSC7577_TOKEN' not in os.environ; "
            "assert os.environ['PIC_OSC7577_TOKEN'] == 'tok-secret-123'; "
            "assert os.environ['PIC_HOST_PID'] == str(os.getppid()); "
            "sys.exit(7)"
        ),
    ])
    monkeypatch.setattr("shutil.which", lambda cmd: cmd)
    with pytest.raises(SystemExit) as exc:
        launch(backend, spec, Config(), env={"OSC7577_TOKEN": "tok-secret-123"})

    assert exc.value.code == 7
    assert "^PIC_OSC7577_TOKEN$" in backend.seen_spec.preserves
    assert "^PIC_HOST_PID$" in backend.seen_spec.preserves
    assert "OSC7577_TOKEN" not in backend.seen_env
    assert backend.seen_env["PIC_OSC7577_TOKEN"] == "tok-secret-123"
    assert backend.seen_env["PIC_HOST_PID"] == str(os.getpid())


def test_launch_with_osc7577_token_skips_bridge_for_non_pi_command(tmp_path, monkeypatch):
    """`pic -c bash` does not bridge OSC7577_TOKEN and execs directly."""
    spec = RuntimeSpec(
        workspace=tmp_path,
        shares=[tmp_path],
        preserves=[],
        runtime=None,
        project=None,
        command=["bash"],
    )
    backend = _FakeBackend(["/bin/true"])
    calls = []
    monkeypatch.setattr("shutil.which", lambda cmd: cmd)
    monkeypatch.setattr(os, "execv", lambda binary, argv: calls.append((binary, argv)))

    launch(backend, spec, Config(), env={"OSC7577_TOKEN": "tok-secret-123"})

    assert calls == [("/bin/true", ["/bin/true"])]
    assert "^PIC_OSC7577_TOKEN$" not in backend.seen_spec.preserves


def test_launch_with_env_set_injects_and_preserves(tmp_path, monkeypatch):
    spec = RuntimeSpec(
        workspace=tmp_path,
        shares=[tmp_path],
        preserves=[],
        runtime=None,
        project=None,
        command=["pi"],
    )
    backend = _FakeBackend(["/bin/true"])
    calls = []
    monkeypatch.setattr("shutil.which", lambda cmd: cmd)
    monkeypatch.setattr(
        os, "execve", lambda binary, argv, env: calls.append((binary, argv, dict(env)))
    )

    cfg = Config(env_set={"PLAYWRIGHT_MCP_CDP_ENDPOINT": "http://127.0.0.1:9222"})
    launch(backend, spec, cfg, env={"PATH": "/bin"})

    assert "^PLAYWRIGHT_MCP_CDP_ENDPOINT$" in backend.seen_spec.preserves
    assert backend.seen_env["PLAYWRIGHT_MCP_CDP_ENDPOINT"] == "http://127.0.0.1:9222"
    assert calls == [(
        "/bin/true",
        ["/bin/true"],
        {"PATH": "/bin", "PLAYWRIGHT_MCP_CDP_ENDPOINT": "http://127.0.0.1:9222"},
    )]


def test_launch_with_env_set_and_bridge_merges_into_child_env(tmp_path, monkeypatch):
    spec = RuntimeSpec(
        workspace=tmp_path,
        shares=[tmp_path],
        preserves=[],
        runtime=None,
        project=None,
        command=["pi"],
    )
    backend = _FakeBackend([
        sys.executable,
        "-c",
        (
            "import os, sys; "
            "assert os.environ['PLAYWRIGHT_MCP_CDP_ENDPOINT'] == 'http://127.0.0.1:9222'; "
            "assert os.environ['PIC_OSC7577_TOKEN'] == 'tok'; "
            "sys.exit(0)"
        ),
    ])
    monkeypatch.setattr("shutil.which", lambda cmd: cmd)
    cfg = Config(env_set={"PLAYWRIGHT_MCP_CDP_ENDPOINT": "http://127.0.0.1:9222"})
    with pytest.raises(SystemExit) as exc:
        launch(backend, spec, cfg, env={"OSC7577_TOKEN": "tok"})

    assert exc.value.code == 0
    assert "^PLAYWRIGHT_MCP_CDP_ENDPOINT$" in backend.seen_spec.preserves

