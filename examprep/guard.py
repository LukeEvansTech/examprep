"""Who may use the browser routes. Sign-in for Examprep is not decided, so the routes carry no
session or token and every page shows the first user's progress; the browser's own headers are the
check. The upload routes use the Bearer key instead and are not guarded here.

The idea is ``browser_guard`` of redditvault's ``webapp/api_auth.py``.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import HTTPException, Request

LOCAL = {"localhost", "127.0.0.1", "::1"}


def hostname(host: str) -> str:
    """A Host header's name, lower case, without port or brackets."""
    return (urlsplit("//" + host.strip()).hostname or "").lower()


def allowed_hosts(public_url: str, extra: str) -> set[str]:
    """Localhost, the host of the public URL, and any listed in ``extra`` (comma separated)."""
    names = set(LOCAL)
    if public_url:
        names.add(hostname(urlsplit(public_url).netloc))
    names.update(hostname(h) for h in extra.split(",") if h.strip())
    names.discard("")
    return names


def browser_guard(request: Request) -> None:
    """The Host must be one of ours, or a hostile name that resolves here (DNS rebinding) could
    read the pages. A mutation must not come from another site: ``Sec-Fetch-Site`` and ``Origin``
    are the browser's own, so a page on another site cannot forge them. A request with neither
    (curl) passes: it is not a browser acting for a signed-in person."""
    host = request.headers.get("host")
    if not host or hostname(host) not in request.app.state.hosts:
        raise HTTPException(400, "Unknown host")
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if site == "cross-site":
        raise HTTPException(403, "Cross-site request refused")
    if origin is not None and urlsplit(origin).netloc != host:
        raise HTTPException(403, "Cross-origin request refused")
    if site == "same-site" and origin is None:  # cannot tell which host sent it
        raise HTTPException(403, "Cross-origin request refused")
