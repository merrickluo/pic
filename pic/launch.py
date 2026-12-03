"""Orchestration: config -> backend selection -> spec -> exec."""

import os
import re
import shlex
import shutil
import signal
import subprocess
import sys

from .backends import BACKENDS, select_backend
from .config import load_config
from .spec import assemble, inner_command
from .util import PicError, die

_OSC7577_BRIDGE_PRESERVES = ("^PIC_OSC7577_TOKEN$", "^PIC_HOST_PID$")


def _should_bridge_osc7577(spec, env):
    return (
        bool(env.get("OSC7577_TOKEN"))
        and bool(spec.command)
        and os.path.basename(spec.command[0]) == "pi"
    )


def _run_bridged(binary, argv, child_env):
    """Run the container as a child process so `pic` stays alive as the
    host owning process for OSC 7577 session restore."""
    proc = subprocess.Popen([binary] + argv[1:], env=child_env)
    prev_handlers = {}
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        def _forward(signum, _frame):
            if proc.poll() is None:
                try:
                    proc.send_signal(signum)
                except ProcessLookupError:
                    pass
        prev_handlers[sig] = signal.signal(sig, _forward)
    try:
        rc = proc.wait()
    finally:
        for sig, handler in prev_handlers.items():
            signal.signal(sig, handler)
    if rc < 0:
        sys.exit(128 + (-rc))
    sys.exit(rc)


def config_project_dir(parsed, env):
    """The directory whose .pic/config.toml is read, or None with
    --no-project.

    Defaults to the cwd so a bare `pic` inside a project picks up its
    .pic/config.toml, matching the workspace fallback in spec.assemble.
    """
    if parsed.no_project or env.get("PIC_NO_PROJECT"):
        return None
    return parsed.project_dir or os.getcwd()


def run_pic(parsed, env=None):
    """Resolve the backend and launch the container.  Never returns on
    success (os.execv replaces the process)."""
    env = env if env is not None else os.environ
    config = load_config(config_project_dir(parsed, env), env=env,
                         parsed=parsed)
    backend = select_backend(config, env)
    spec = assemble(config, parsed.project_dir,
                    inner_command(config.command, parsed.inner), env=env)
    if not config.no_project:
        spec.project = backend.project_env(spec.workspace, config)
    try:
        backend.validate(spec, config, env)
        if not parsed.dry_run:
            backend.prepare(spec, config, env)
    except PicError as e:
        die(str(e))
    if parsed.dry_run:
        dry_env = _apply_env_set(spec, config, env) or env
        print(shlex.join(backend.build_argv(spec, config, dry_env)))
        return 0
    launch(backend, spec, config, env)


def _apply_env_set(spec, config, env):
    """Apply config.env_set to a copy of ENV and register exact preserves.

    Returns the modified env dict, or None when config.env_set is empty.
    """
    if not config.env_set:
        return None
    child_env = dict(env)
    for key, value in config.env_set.items():
        child_env[key] = value
        pattern = f"^{re.escape(key)}$"
        if pattern not in spec.preserves:
            spec.preserves.append(pattern)
    return child_env


def launch(backend, spec, config, env=None):
    """Run the container command assembled by BACKEND; never returns."""
    env = env if env is not None else os.environ
    bridge = _should_bridge_osc7577(spec, env)
    child_env = _apply_env_set(spec, config, env)
    if bridge:
        child_env = dict(env) if child_env is None else child_env
        token = child_env.pop("OSC7577_TOKEN")
        child_env["PIC_OSC7577_TOKEN"] = token
        child_env["PIC_HOST_PID"] = str(os.getpid())
        for pattern in _OSC7577_BRIDGE_PRESERVES:
            if pattern not in spec.preserves:
                spec.preserves.append(pattern)
    argv = backend.build_argv(spec, config, child_env if child_env is not None else env)
    binary = shutil.which(argv[0])
    if binary is None:
        die(f"pic: command not found: {argv[0]}")
    os.chdir(spec.workspace)
    if bridge:
        _run_bridged(binary, argv, child_env)
    if child_env is not None:
        os.execve(binary, [binary] + argv[1:], child_env)
    else:
        os.execv(binary, [binary] + argv[1:])


def list_backends():
    """Name, availability and platforms of every registered backend."""
    for name, backend in BACKENDS.items():
        yield name, backend.available(), backend.platforms
