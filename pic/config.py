"""Configuration: builtin defaults, TOML (user + project), env, flags.

Precedence (low to high):

    builtin defaults
      < ~/.config/pic/config.toml
      < <project>/.pic/config.toml
      < environment (PIC_BACKEND, PIC_SHARE, PIC_PRESERVE, PIC_RUNTIME, ...)
      < command line flags
"""

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import resources
from .util import die, expand_path

USER_CONFIG = "~/.config/pic/config.toml"
PROJECT_CONFIG = ".pic/config.toml"

#: Default paths shared into the container (existing ones only; `~`, $HOME
#: and {uid} are expanded later).  The workspace itself is always shared.
DEFAULT_SHARES = [
    "/tmp",
    "~/.agents",
    "~/.pi",
    "~/.ssh",
    "~/.gitconfig",
]

#: Default environment variable regexps passed into the container:
#: LLM provider API keys and similar secrets.
DEFAULT_PRESERVES = [
    r"^(ANTHROPIC|OPENAI|KIMI|MOONSHOT|DEEPSEEK|GEMINI|GOOGLE|OPENROUTER|"
    r"GROQ|MISTRAL|XAI|TOGETHER|AZURE_OPENAI|HF|HUGGING_FACE)_",
]


@dataclass
class Config:
    """Merged configuration; the single object backends read from."""

    backend: str = "auto"                      # guix | oci | auto
    command: str = "pi"                        # default inner command
    extra_shares: list[str] = field(default_factory=list)
    extra_preserves: list[str] = field(default_factory=list)
    env_set: dict[str, str] = field(default_factory=dict)
    runtime: str | None = None                 # --runtime / PIC_RUNTIME
    no_project: bool = False

    guix_manifest: str | None = None           # default: ~/.config/pic/manifest.scm or shipped example
    guix_channels: list[str] = field(default_factory=list)
    guix_network: bool = True
    guix_profile_cache: bool = True            # build once, launch with -p

    oci_driver: str = "auto"                   # podman | docker | auto
    oci_image: str = "ghcr.io/merrickluo/pi-agent:latest"
    oci_network: str = "host"

    apple_image: str = "ghcr.io/merrickluo/pi-agent:latest"
    apple_network: str = "default"
    apple_init: bool = True
    apple_ssh: bool = True

    @property
    def shares(self):
        return DEFAULT_SHARES + self.extra_shares

    @property
    def preserves(self):
        return DEFAULT_PRESERVES + self.extra_preserves


def _as_list(value):
    """Return VALUE as a list; a bare string becomes a single entry."""
    return value if isinstance(value, list) else [value]


def _read_toml(path):
    """Return the parsed TOML, or {} when the file does not exist."""
    if not path.is_file():
        return {}
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        die(f"pic: bad configuration file {path}: {e}")


def _apply_toml(cfg, data, source):
    pic = data.get("pic", {})
    if "backend" in pic:
        cfg.backend = str(pic["backend"])
    if "command" in pic:
        cfg.command = str(pic["command"])
    if "no_project" in pic:
        cfg.no_project = bool(pic["no_project"])
    shares = data.get("shares", {})
    if "add" in shares:
        cfg.extra_shares += [str(p) for p in _as_list(shares["add"])]
    env = data.get("env", {})
    if "preserve" in env:
        cfg.extra_preserves += [str(r) for r in _as_list(env["preserve"])]
    if "set" in env:
        if not isinstance(env["set"], dict):
            die(f"pic: bad configuration file {source}: [env.set] must be a table")
        for key, value in env["set"].items():
            cfg.env_set[str(key)] = str(value)
    guix = data.get("backend", {}).get("guix", {})
    if "manifest" in guix:
        cfg.guix_manifest = str(guix["manifest"])
    if "channels" in guix:
        cfg.guix_channels = [str(c) for c in _as_list(guix["channels"])]
    if "network" in guix:
        cfg.guix_network = bool(guix["network"])
    if "profile_cache" in guix:
        cfg.guix_profile_cache = bool(guix["profile_cache"])
    oci = data.get("backend", {}).get("oci", {})
    if "driver" in oci:
        cfg.oci_driver = str(oci["driver"])
    if "image" in oci:
        cfg.oci_image = str(oci["image"])
    if "network" in oci:
        cfg.oci_network = str(oci["network"])
    apple = data.get("backend", {}).get("apple", {})
    if "image" in apple:
        cfg.apple_image = str(apple["image"])
    if "network" in apple:
        cfg.apple_network = str(apple["network"])
    if "init" in apple:
        cfg.apple_init = bool(apple["init"])
    if "ssh" in apple:
        cfg.apple_ssh = bool(apple["ssh"])


def _apply_env(cfg, env):
    if env.get("PIC_BACKEND"):
        cfg.backend = env["PIC_BACKEND"]
    if env.get("PIC_COMMAND"):
        cfg.command = env["PIC_COMMAND"]
    for entry in env.get("PIC_SHARE", "").split(":"):
        if entry:
            cfg.extra_shares.append(entry)
    for regexp in env.get("PIC_PRESERVE", "").split():
        cfg.extra_preserves.append(regexp)
    if env.get("PIC_RUNTIME"):
        cfg.runtime = env["PIC_RUNTIME"]
    if env.get("PIC_NO_PROJECT"):
        cfg.no_project = True


def _apply_cli(cfg, parsed):
    if parsed.backend:
        cfg.backend = parsed.backend
    if parsed.command:
        cfg.command = parsed.command
    cfg.extra_shares += parsed.shares
    cfg.extra_preserves += parsed.preserves
    if parsed.runtime:
        cfg.runtime = parsed.runtime
    if parsed.no_project:
        cfg.no_project = True


def load_config(project_dir=None, env=None, parsed=None):
    """Load and merge the configuration.  Parsed is the cli.Parsed result."""
    env = env if env is not None else os.environ
    cfg = Config()
    user_config = Path(expand_path(USER_CONFIG, env))
    _apply_toml(cfg, _read_toml(user_config), user_config)
    if project_dir:
        _apply_toml(cfg, _read_toml(Path(project_dir) / PROJECT_CONFIG),
                    PROJECT_CONFIG)
    _apply_env(cfg, env)
    if parsed is not None:
        _apply_cli(cfg, parsed)
    if cfg.guix_manifest is None:
        cfg.guix_manifest = str(resources.default_manifest(env))
    return cfg
