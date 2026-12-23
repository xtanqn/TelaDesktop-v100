"""Backend-supplied ``fix.route`` values must resolve in the hand-written router.

``app/validate.py`` tells the workbench where to send the user ("去下载",
"查看硬件", "查看服务"). Those hashes are strings, so a typo or a route that was
renamed on the frontend silently degrades to the 404 page. ``V26_SERVE_RUNNING``
shipped pointing at ``#/serve``, which the router never handled; it only stayed
invisible because ``serve_running`` is hard-coded ``False``.
"""

from __future__ import annotations

import re
from pathlib import Path

from app import main as main_mod

ROUTER = Path(main_mod.__file__).resolve().parent.parent / "web" / "src" / "lib" / "router.ts"


def _router_segments() -> set[str]:
    """Top-level hash segments ``parseHash`` maps to a real route."""
    source = ROUTER.read_text(encoding="utf-8")
    return set(re.findall(r'parts\[0\] === "([a-z]+)"', source))


def _backend_routes() -> list[tuple[str, str]]:
    """Every ``"route": "#/..."`` literal in ``app/*.py``, with its origin."""
    root = Path(main_mod.__file__).resolve().parent
    pattern = re.compile(r'"route":\s*"(#/[^"]*)"')
    found: list[tuple[str, str]] = []
    for path in sorted(root.glob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for match in pattern.finditer(line):
                found.append((f"{path.name}:{lineno}", match.group(1)))
    return found


def test_router_file_is_present() -> None:
    assert ROUTER.is_file(), f"router not found at {ROUTER}"


def test_backend_routes_have_a_matching_frontend_route() -> None:
    segments = _router_segments()
    assert {"generate", "queue", "library", "assets", "settings", "serve", "soon"} <= segments

    unknown: list[str] = []
    for origin, route in _backend_routes():
        parts = [part for part in route.lstrip("#").split("/") if part]
        # ``#/`` is the overview route.
        if not parts:
            continue
        if parts[0] not in segments:
            unknown.append(f"{origin} → {route}")

    assert not unknown, "route targets with no frontend handler: " + ", ".join(unknown)


def test_serve_route_targets_the_service_console() -> None:
    """The M6 placeholder was replaced; the fix must land on the real page."""
    routes = [route for _, route in _backend_routes()]
    assert "#/serve" in routes
    assert "#/soon/serve" not in routes
