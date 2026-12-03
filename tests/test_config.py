"""Tests for configuration loading and precedence (pic/config.py)."""

import pytest

import pic.cli as cli
import pic.config as config


def write_toml(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def load(project_dir=None, env=None, parsed=None):
    env = {"HOME": "/home/tester"} if env is None else env
    return config.load_config(project_dir, env=env, parsed=parsed)


def user_config(home):
    return home / ".config" / "pic" / "config.toml"


# --- defaults -------------------------------------------------------

def test_builtin_defaults():
    cfg = load()
    assert cfg.backend == "auto"
    assert cfg.command == "pi"
    assert cfg.oci_image == "ghcr.io/merrickluo/pi-agent:latest"
    assert any("~/.agents" in s for s in cfg.shares)
    assert any("ANTHROPIC" in r for r in cfg.preserves)
    assert cfg.guix_manifest  # shipped default resolved


# --- .pic/config.toml layers ------------------------------------------

def test_project_toml_overrides_and_appends(tmp_path):
    write_toml(tmp_path / ".pic" / "config.toml", """
[pic]
backend = "oci"
no_project = true

[shares]
add = ["~/.config/mytool"]

[env]
preserve = ["^MYCORP_"]

[backend.oci]
image = "registry.example/pi:1"
""")
    cfg = load(project_dir=str(tmp_path))
    assert cfg.backend == "oci"
    assert cfg.no_project
    assert cfg.extra_shares == ["~/.config/mytool"]
    assert cfg.extra_preserves == ["^MYCORP_"]
    assert cfg.oci_image == "registry.example/pi:1"


def test_user_toml_applied_without_project(tmp_path):
    write_toml(user_config(tmp_path), """
[backend.guix]
channels = ["/home/tester/projs/meex"]
""")
    cfg = load(env={"HOME": str(tmp_path)})
    assert cfg.guix_channels == ["/home/tester/projs/meex"]


def test_project_toml_wins_over_user(tmp_path):
    write_toml(user_config(tmp_path), '[pic]\nbackend = "guix"\n')
    write_toml(tmp_path / "proj" / ".pic" / "config.toml",
               '[pic]\nbackend = "oci"\n')
    cfg = load(project_dir=str(tmp_path / "proj"),
               env={"HOME": str(tmp_path)})
    assert cfg.backend == "oci"


def test_shipped_manifest_fallback(tmp_path):
    env = {"HOME": str(tmp_path), "PATH": "/bin"}
    cfg = load(env=env)
    assert cfg.guix_manifest.endswith("guix/manifest.scm")


def test_user_manifest_default(tmp_path):
    manifest = tmp_path / ".config" / "pic" / "manifest.scm"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("(specifications->manifest '())\n")
    env = {"HOME": str(tmp_path), "PATH": "/bin"}
    cfg = load(env=env)
    assert cfg.guix_manifest == str(manifest)


def test_toml_string_values_are_single_entries(tmp_path):
    write_toml(tmp_path / ".pic" / "config.toml", """
[shares]
add = "~/mytool"

[env]
preserve = "^MYCORP_"

[backend.guix]
channels = "~/projs/meex"
""")
    cfg = load(project_dir=str(tmp_path))
    assert cfg.extra_shares == ["~/mytool"]
    assert cfg.extra_preserves == ["^MYCORP_"]
    assert cfg.guix_channels == ["~/projs/meex"]


def test_bad_toml_dies(tmp_path, capsys):
    write_toml(tmp_path / ".pic" / "config.toml", "[unclosed\n")
    with pytest.raises(SystemExit) as exc:
        load(project_dir=str(tmp_path))
    assert exc.value.code == 1
    assert "bad configuration file" in capsys.readouterr().err


# --- guix backend options --------------------------------------------

def test_guix_profile_cache_default_on():
    assert load().guix_profile_cache is True


def test_guix_profile_cache_toml_off(tmp_path):
    write_toml(tmp_path / ".pic" / "config.toml",
               "[backend.guix]\nprofile_cache = false\n")
    assert load(project_dir=str(tmp_path)).guix_profile_cache is False


# --- default command ------------------------------------------------

def test_toml_command(tmp_path):
    write_toml(tmp_path / ".pic" / "config.toml", '[pic]\ncommand = "claude"\n')
    cfg = load(project_dir=str(tmp_path))
    assert cfg.command == "claude"


def test_env_command_overrides_toml(tmp_path):
    write_toml(tmp_path / ".pic" / "config.toml", '[pic]\ncommand = "claude"\n')
    env = {"HOME": "/home/tester", "PIC_COMMAND": "fish"}
    cfg = load(project_dir=str(tmp_path), env=env)
    assert cfg.command == "fish"


def test_cli_command_wins_over_env():
    env = {"HOME": "/home/tester", "PIC_COMMAND": "fish"}
    parsed = cli.Parsed(command="aider")
    cfg = load(env=env, parsed=parsed)
    assert cfg.command == "aider"


# --- environment and flags ------------------------------------------

def test_env_overrides_project(tmp_path):
    write_toml(tmp_path / ".pic" / "config.toml", '[pic]\nbackend = "guix"\n')
    env = {"HOME": "/home/tester", "PIC_BACKEND": "oci",
           "PIC_SHARE": "/a:/b", "PIC_PRESERVE": "^A_ ^B_",
           "PIC_RUNTIME": "img:1", "PIC_NO_PROJECT": "1"}
    cfg = load(project_dir=str(tmp_path), env=env)
    assert cfg.backend == "oci"
    assert cfg.extra_shares == ["/a", "/b"]
    assert cfg.extra_preserves == ["^A_", "^B_"]
    assert cfg.runtime == "img:1"
    assert cfg.no_project


def test_cli_wins_over_env():
    env = {"HOME": "/home/tester", "PIC_BACKEND": "oci"}
    parsed = cli.Parsed(backend="guix", shares=["/cli"], preserves=["^C_"],
                        runtime="prof", no_project=True)
    cfg = load(env=env, parsed=parsed)
    assert cfg.backend == "guix"
    assert cfg.extra_shares == ["/cli"]
    assert cfg.extra_preserves == ["^C_"]
    assert cfg.runtime == "prof"
    assert cfg.no_project


def test_accumulation_order(tmp_path):
    # shares/preserves accumulate: project first, then env, then flags
    write_toml(tmp_path / ".pic" / "config.toml", """
[shares]
add = ["/proj"]

[env]
preserve = ["^PROJ_"]
""")
    env = {"HOME": "/home/tester", "PIC_SHARE": "/env",
           "PIC_PRESERVE": "^ENV_"}
    parsed = cli.Parsed(shares=["/cli"], preserves=["^CLI_"])
    cfg = load(project_dir=str(tmp_path), env=env, parsed=parsed)
    assert cfg.extra_shares == ["/proj", "/env", "/cli"]
    assert cfg.extra_preserves == ["^PROJ_", "^ENV_", "^CLI_"]


# --- [env.set] ------------------------------------------------------

def test_env_set_default_empty():
    assert load().env_set == {}


def test_env_set_user_and_project_merge(tmp_path):
    write_toml(user_config(tmp_path), """
[env.set]
FOO = "from-user"
BAR = "user-only"
""")
    write_toml(tmp_path / "proj" / ".pic" / "config.toml", """
[env.set]
FOO = "from-project"
BAZ = "proj-only"
""")
    cfg = load(project_dir=str(tmp_path / "proj"),
               env={"HOME": str(tmp_path)})
    assert cfg.env_set == {
        "FOO": "from-project",
        "BAR": "user-only",
        "BAZ": "proj-only",
    }


def test_env_set_rejects_non_table(tmp_path, capsys):
    write_toml(tmp_path / ".pic" / "config.toml", '[env]\nset = "FOO=bar"\n')
    with pytest.raises(SystemExit) as exc:
        load(project_dir=str(tmp_path))
    assert exc.value.code == 1
    assert "env.set" in capsys.readouterr().err
