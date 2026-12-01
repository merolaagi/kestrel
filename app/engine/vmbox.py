"""The Sandbox block's tools: a throwaway Linux machine on the desktop of the person running the agent.

Kestrel Desktop starts one machine per run on the run's first sandbox step (Apple's container tool gives each its own
small virtual machine; Docker, OrbStack, Colima and Podman also work) and removes it when the run ends. Files live in
/work, which stays readable from the app afterwards. Folders the person shared in the app can be mounted read-only.

Nothing here runs on the Kestrel server: the server only queues the steps and keeps what they printed."""
from __future__ import annotations

import re

from .. import desktop


def tools(cfg: dict, person, run_key: str, on_use=None) -> dict:
    conf = {"image": cfg.get("image") or "python:3.12-slim", "network": "allowlist" if cfg.get("network") == "allowlist" else "none",
            "allowed_domains": [d for d in (cfg.get("allowed_domains") or []) if d], "folders": [f for f in (cfg.get("folders") or []) if f],
            "timeout_s": int(cfg.get("timeout_s") or 120), "cpus": int(cfg.get("cpus") or 2), "memory_gb": int(cfg.get("memory_gb") or 2)}

    async def step(op: str, args: dict) -> str:
        if on_use:
            on_use()
        try:
            r = await desktop.call(person.id, op, {**args, "run": run_key, "config": conf}, timeout=max(90, conf["timeout_s"] + 600))
        except desktop.NoDesktop as e:
            return f"Error: {e}".replace("browser steps run in its test browser", "sandbox steps run on that computer")
        return r.get("text") if r.get("ok") else "Error: " + (r.get("text") or "the step failed")

    async def run_(a):
        return await step("sandbox_run", {"command": str(a.get("command") or "")[:20000]})

    async def py(a):
        return await step("sandbox_python", {"code": str(a.get("code") or "")[:200000]})

    async def write(a):
        return await step("sandbox_write", {"path": str(a.get("path") or ""), "content": str(a.get("content") or "")[:2_000_000]})

    async def read(a):
        return await step("sandbox_read", {"path": str(a.get("path") or "")})

    async def files(a):
        return await step("sandbox_files", {"path": str(a.get("path") or ".")})

    o = lambda props, req=(): {"type": "object", "properties": props, "required": list(req)}  # noqa: E731
    s = {"type": "string"}
    net = "no network" if conf["network"] == "none" else f"network only to {', '.join(conf['allowed_domains']) or 'nothing'}"
    where = f"a throwaway Linux machine ({conf['image']}, {net}); files in /work" + \
            (f"; shared read-only: {', '.join('/mnt/' + f for f in conf['folders'])}" if conf["folders"] else "")
    return {
        "sandbox_run": (run_, f"Run a shell command in {where}. Returns the exit code and output.", o({"command": s}, ["command"])),
        "sandbox_python": (py, f"Run a Python program in {where}. Print what you need to see.", o({"code": s}, ["code"])),
        "sandbox_write": (write, "Write a text file under /work in the sandbox.", o({"path": s, "content": s}, ["path", "content"])),
        "sandbox_read": (read, "Read a text file (or list a folder) under /work in the sandbox.", o({"path": s}, ["path"])),
        "sandbox_files": (files, "List the files under /work in the sandbox.", o({"path": s})),
    }


def backticked(text: str) -> str | None:
    m = re.search(r"`([^`]+)`", text or "")
    return m.group(1) if m else None
