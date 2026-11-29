"""Sandbox for agent-written Python. Ported from DNN AgentLab (agentlab.py, MIT License, same author).

Model-written code never runs as you: a throwaway folder, a separate process with no secrets, CPU/memory/file
limits, an audit-hook guard (no network, no programs, writes only inside its folder, home folder unreadable),
inside the strongest OS sandbox available (macOS sandbox-exec, or Linux unshare -rn)."""
import json
import os
import subprocess
import sys

# ---- the code sandbox: model-written code never runs as you ----
SANDBOX_GUARD = r"""
import json, os, sys
limits = json.loads(os.environ.get("SANDBOX_LIMITS") or "{}")
try:
    import resource

    def cap(kind, value):
        try:
            resource.setrlimit(kind, (value, value))
        except (ValueError, OSError):
            pass

    cap(resource.RLIMIT_CPU, int(limits.get("seconds", 20)) + 1)
    cap(resource.RLIMIT_FSIZE, int(limits.get("file_mb", 10)) * 2 ** 20)
    if sys.platform != "darwin":
        cap(resource.RLIMIT_AS, int(limits.get("memory_mb", 1024)) * 2 ** 20)
except ImportError:
    pass

WORK = os.path.realpath(os.getcwd())
KEEP = [WORK] + sorted({os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix,
                                                      os.path.dirname(os.path.realpath(sys.executable)))})
PRIVATE = [os.path.realpath(p) for p in json.loads(os.environ.get("SANDBOX_PRIVATE") or "[]")]
REFUSED = ("socket.", "subprocess.", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork",
           "os.forkpty", "os.kill", "os.killpg", "pty.", "ctypes.", "webbrowser.", "urllib.Request")
WRITES = ("os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.symlink", "os.link",
          "os.truncate", "os.utime", "shutil.rmtree", "shutil.copyfile", "shutil.move")
LISTS = ("os.listdir", "os.scandir")


def inside(path, roots):
    try:
        p = os.path.realpath(os.fsdecode(path))
    except TypeError:
        return False
    return any(p == r or p.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def private(path):
    return inside(path, PRIVATE) and not inside(path, KEEP)


def hook(event, args):
    if event.startswith(REFUSED):
        raise PermissionError(f"sandbox: {event} is not allowed")
    if event == "import" and args and args[0] in ("ctypes", "_ctypes"):
        raise ImportError("sandbox: ctypes is not available")
    if event == "open":
        path, mode, flags = (list(args) + [None, None])[:3]
        if path is None or isinstance(path, int):
            return
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC))
        if writing and str(os.fsdecode(path)).endswith((".so", ".dylib", ".pyd")):
            raise PermissionError("sandbox: writing compiled extensions is not allowed")
        if writing and not inside(path, [WORK]):
            raise PermissionError(f"sandbox: writing {os.fsdecode(path)} is not allowed; write inside the working folder")
        if private(path):
            raise PermissionError(f"sandbox: reading {os.fsdecode(path)} is not allowed")
    elif event.startswith(WRITES):
        for a in args:
            if isinstance(a, (str, bytes, os.PathLike)) and not inside(a, [WORK]):
                raise PermissionError(f"sandbox: {event} outside the working folder is not allowed")
    elif event in LISTS and args and args[0] is not None and private(args[0]):
        raise PermissionError(f"sandbox: listing {os.fsdecode(args[0])} is not allowed")


try:
    # fork_exec starts programs without raising an audit event, so it is replaced outright;
    # subprocess still imports, and refuses when used
    import _posixsubprocess

    def _refused(*args, **kwargs):
        raise PermissionError("sandbox: starting programs is not allowed")

    _posixsubprocess.fork_exec = _refused
except ImportError:
    pass

sys.addaudithook(hook)
del hook
exec(compile(sys.argv[1], "<agent code>", "exec"), {"__name__": "__main__"})
"""

SANDBOX_LIMITS = {"seconds": 20, "memory_mb": 1024, "file_mb": 10, "output": 4000}
_SANDBOX_LAYER = None   # decided once per process: (command prefix, description, why not stronger)


def _probe(prefix, work, env):
    try:
        done = subprocess.run(prefix + [sys.executable, "-I", "-c", SANDBOX_GUARD, "print('ok')"], cwd=work,
                              env=env, capture_output=True, text=True, timeout=20)
        return done.stdout.strip() == "ok", (done.stderr or done.stdout).strip()[-200:]
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)


def _sbpl(text):
    return text.replace("\\", "\\\\").replace('"', '\\"')


def sandbox_layer(work, env):
    """The strongest operating-system sandbox this machine offers, checked once with a probe."""
    global _SANDBOX_LAYER
    if _SANDBOX_LAYER is None:
        import platform
        import shutil
        system, candidates = platform.system(), []
        if system == "Darwin" and shutil.which("sandbox-exec"):
            candidates.append(("macos", "macOS sandbox-exec: no network, writes only to the working folder, "
                                        "home folder unreadable"))
        if system == "Linux" and shutil.which("unshare"):
            candidates.append(("unshare", "Linux namespace with no network (unshare -rn)"))
        _SANDBOX_LAYER = (None, None, f"no operating-system sandbox is available on {system}")
        for kind, description in candidates:
            ok, why = _probe(_prefix(kind, work), work, env)
            if ok:
                _SANDBOX_LAYER = (kind, description, None)
                break
            _SANDBOX_LAYER = (None, None, f"{description.split(':')[0]} would not start ({why or 'no reason given'})")
    return _SANDBOX_LAYER


def _prefix(kind, work):
    if kind == "unshare":
        return ["unshare", "-rn"]
    if kind == "macos":
        home = os.path.realpath(os.path.expanduser("~"))
        keep = sorted({os.path.realpath(p) for p in (work, sys.prefix, sys.base_prefix, sys.exec_prefix,
                                                     os.path.dirname(os.path.realpath(sys.executable)))})
        profile = "\n".join(["(version 1)", "(allow default)", "(deny network*)", "(deny process-fork)",
                             "(deny file-write*)",
                             f'(allow file-write* (subpath "{_sbpl(os.path.realpath(work))}") (literal "/dev/null"))',
                             f'(deny file-read* (subpath "{_sbpl(home)}"))',
                             "(allow file-read* " + " ".join(f'(subpath "{_sbpl(k)}")' for k in keep) + ")"])
        return ["sandbox-exec", "-p", profile]
    return []


def run_sandboxed(code, seconds=None):
    """Run model-written code in a throwaway folder, as a separate process with no secrets, under limits,
    inside the strongest sandbox this machine has. Returns what it printed, or why it was stopped."""
    import tempfile
    limits = dict(SANDBOX_LIMITS, **({"seconds": seconds} if seconds else {}))
    with tempfile.TemporaryDirectory(prefix="agent-code-") as work:
        env = {"PATH": "/usr/bin:/bin", "HOME": work, "TMPDIR": work, "LANG": "C.UTF-8",
               "SANDBOX_LIMITS": json.dumps(limits),
               "SANDBOX_PRIVATE": json.dumps([os.path.expanduser("~")])}
        kind, _, _ = sandbox_layer(work, env)
        command = _prefix(kind, work) + [sys.executable, "-I", "-c", SANDBOX_GUARD, code]
        try:
            done = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True,
                                  timeout=limits["seconds"])
        except subprocess.TimeoutExpired:
            return f"Error: stopped after {limits['seconds']} seconds."
        out = (done.stdout + done.stderr)[-limits["output"]:]
        return out or "(no output)"
