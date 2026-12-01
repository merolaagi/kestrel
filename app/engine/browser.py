"""The Test browser block's tools. Each one is a step Kestrel Desktop does in its test browser.

The desktop answers with the page's title, address and readable text, where every link, button and field is numbered
like `[12] button "Sign in"`. The model clicks and types by those numbers. Screenshots are saved on the server and
shown in the Timeline; the model gets their address, not the pixels.

Addresses are checked here before anything is sent. Private networks are refused unless the block allows them by name
(so a block can test `localhost:3000` on the desktop when its allowed sites say so). Allowed sites limit every
navigation, including where a click lands."""
from __future__ import annotations

from urllib.parse import urlparse

from .. import desktop

READ_OPS = ("browser_open", "browser_read", "browser_scroll", "browser_back", "browser_screenshot")
ACT_OPS = ("browser_click", "browser_type")
LOCAL = ("localhost", "127.0.0.1", "[::1]", "::1")


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def allowed(url: str, domains: list[str]) -> str | None:
    """None when the address may be opened, else the reason it may not."""
    u = urlparse(url or "")
    if u.scheme not in ("http", "https"):
        return "Only http and https addresses can be opened"
    h = _host(url)
    if not h:
        return "That is not a web address"
    named = [d.lower().strip().lstrip("*.") for d in domains or [] if d.strip()]
    ok_named = any(h == d or h.endswith("." + d) for d in named)
    private = h in LOCAL or h.endswith(".local") or h.endswith(".localhost") or h.startswith(("10.", "192.168.", "169.254.")) or \
        any(h.startswith(f"172.{i}.") for i in range(16, 32))
    if private and not ok_named:
        return f"{h} is on a private network; add it to the block's allowed sites to test it"
    if named and not ok_named:
        return f"{h} is not one of this block's allowed sites ({', '.join(named)})"
    return None


def _fmt(r: dict) -> str:
    if not r.get("ok"):
        return "Error: " + (r.get("text") or "the step failed")
    head = f"{r.get('title') or '(no title)'}\n{r.get('url') or ''}\n\n" if r.get("url") else ""
    shot = f"\n[screenshot: {r['shot']}]" if r.get("shot") else ""
    return (head + (r.get("text") or "")).strip()[:12000] + shot


def tools(cfg: dict, person, company_id: int) -> dict:
    domains = list(cfg.get("allowed_domains") or [])
    act = (cfg.get("mode") or "act") == "act"

    async def run(op: str, args: dict) -> str:
        try:
            r = await desktop.call(person.id, op, args)
        except desktop.NoDesktop as e:
            return f"Error: {e}"
        if r.get("url") and op != "browser_back":
            why = allowed(r["url"], domains)
            if why:
                await desktop.call(person.id, "browser_back", {})
                return f"Refused: that step led to {r['url']}. {why}. Went back."
        return _fmt(r)

    async def open_(a):
        url = str(a.get("url") or "").strip()
        if url and "://" not in url:
            url = "https://" + url
        why = allowed(url, domains)
        return f"Refused: {why}" if why else await run("browser_open", {"url": url})

    async def read(a):
        return await run("browser_read", {})

    async def scroll(a):
        return await run("browser_scroll", {"direction": "up" if str(a.get("direction")).lower() == "up" else "down"})

    async def back(a):
        return await run("browser_back", {})

    async def screenshot(a):
        return await run("browser_screenshot", {})

    async def click(a):
        return await run("browser_click", {"element": int(a.get("element") or 0)})

    async def type_(a):
        return await run("browser_type", {"element": int(a.get("element") or 0), "text": str(a.get("text") or "")[:2000],
                                          "submit": bool(a.get("submit"))})

    obj = lambda props, req=(): {"type": "object", "properties": props, "required": list(req)}  # noqa: E731
    out = {
        "browser_open": (open_, "Open a web address in the test browser. Returns the page text with numbered links, buttons and fields.",
                         obj({"url": {"type": "string"}}, ["url"])),
        "browser_read": (read, "Read the page that is open now, with numbered elements.", obj({})),
        "browser_scroll": (scroll, "Scroll the page and read what comes into view.", obj({"direction": {"type": "string", "enum": ["down", "up"]}})),
        "browser_back": (back, "Go back one page.", obj({})),
        "browser_screenshot": (screenshot, "Take a screenshot of the page (it is saved for the people reviewing the run).", obj({})),
    }
    if act:
        out["browser_click"] = (click, "Click a numbered element on the page.", obj({"element": {"type": "integer"}}, ["element"]))
        out["browser_type"] = (type_, "Type into a numbered field; submit=true presses Enter afterwards.",
                               obj({"element": {"type": "integer"}, "text": {"type": "string"}, "submit": {"type": "boolean"}}, ["element", "text"]))
    return out
