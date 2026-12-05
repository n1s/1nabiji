"""Voice module isolation (VOICE.md §2.2).

app.voice is I/O only: it must never import payment, store, agent, or policy.
Static AST check — guards the PRD §2 rule even as the codebase grows. The
agent never gets a side door through the voice layer, and voice can never
become a path that moves money.
"""

from __future__ import annotations

import ast
from pathlib import Path

VOICE_DIR = Path(__file__).resolve().parents[2] / "backend" / "app" / "voice"
FORBIDDEN = ("payment", "store", "agent", "policy", "merchant", "guard")


def _imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def test_voice_module_isolation() -> None:
    offenders: dict[str, set[str]] = {}
    for py in VOICE_DIR.rglob("*.py"):
        bad = {
            imp
            for imp in _imports_of(py)
            for part in (imp, imp.rsplit(".", 1)[-1])
            if part in FORBIDDEN
        }
        if bad:
            offenders[str(py)] = bad
    assert not offenders, f"backend/app/voice violates isolation: {offenders}"


def test_voice_router_has_no_chat_bypass() -> None:
    """The voice API must stay voice-only. If a chat/AI-completion route ever
    appears here, user text could reach an agent without passing the guard
    screening that the real chat endpoints go through.
    """
    router_src = (VOICE_DIR / "router.py").read_text(encoding="utf-8")
    tree = ast.parse(router_src)
    routes: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"get", "post", "put", "delete", "patch"}
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            routes.add(node.args[0].value)
    # Allowed surface: health, STT, TTS (stream + buffered), token mint.
    # All live under the /api/voice prefix; anything else needs an explicit
    # decision + VOICE.md update.
    allowed = {"/health", "/stt", "/tts", "/tts/stream", "/stt-token"}
    unexpected = routes - allowed
    assert not unexpected, (
        f"unexpected routes in backend/app/voice/router.py: {unexpected} — "
        "a chat bypass here would violate VOICE.md §2.1"
    )
