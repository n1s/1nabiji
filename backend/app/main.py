from __future__ import annotations

import os
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

_MAIN_HERE = Path(__file__).resolve()
# Repo root = first ancestor with .env (operator checkout) or .git (fresh
# clone, CI). Fallback: parents[3] (= backend/app/main.py → repo root).
_PROJECT_ROOT = next(
    (p for p in _MAIN_HERE.parents if (p / ".env").exists() or (p / ".git").exists()),
    _MAIN_HERE.parents[3] if len(_MAIN_HERE.parents) > 3 else _MAIN_HERE.parents[-1],
)
load_dotenv(_PROJECT_ROOT / ".env", override=False)

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from agent import main as agent_main
from app.agent import contract_router as agent_contract_router
from app.channels.telegram import notify_hitl_pending
from app.channels.telegram import router as telegram_router
from app.channels.telegram import service as telegram_service
from app.payment import router as payment_contract_router
from app.policy import contract_router as policy_contract_router
from app.policy import orchestrator as policy_orchestrator
from app.policy.orchestrator import router as policy_router
from app.store import router as store_contract_router
from app.voice import router as voice_router
from guard import main as guard_main
from merchant import main as merchant_main
from merchant.config import settings as merchant_settings
from payment import main as payment_main
from solana_rail import router as solana_router

# Re-import verification helpers after app routers
from guard.merchant_client import MerchantVerificationClient
from payment.guard_client import GuardAndMerchantClient


class _BuildInfo:
    """Runtime identity: deployed commit, or best-effort git state in dev.

    Production deploys are content-only (`git archive` drops `.git`), so
    ``scripts/deploy.sh`` writes ``backend/_build_info.py`` before rsync.
    Locally (and in tests) that module is absent: fall back to reading git
    from the repo root, then to fixed sentinels. Never guess a version.
    """

    def __init__(self) -> None:
        self.version = "unknown"
        self.commit = "unknown"
        self.commit_short = "unknown"
        self.commit_time = ""
        self.source = "unknown"
        self.dirty: bool | None = None
        self.base_url = (
            os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
            or "http://127.0.0.1:8000"
        )

        try:
            from _build_info import (
                BUILD_VERSION,
                COMMIT,
                COMMIT_SHORT,
                COMMIT_TIME,
                DIRTY,
                SOURCE,
            )

            try:
                from _build_info import PUBLIC_BASE_URL

                self.base_url = PUBLIC_BASE_URL.rstrip("/") or self.base_url
            except ImportError:
                pass
            self.version = BUILD_VERSION
            self.commit = COMMIT
            self.commit_short = COMMIT_SHORT
            self.commit_time = COMMIT_TIME
            self.source = SOURCE
            self.dirty = bool(DIRTY)
            return
        except ImportError:
            pass

        git_dir = _PROJECT_ROOT / ".git"
        if not git_dir.exists():
            return
        try:
            import subprocess

            def git(*args: str) -> str:
                return subprocess.run(
                    ["git", "-C", str(_PROJECT_ROOT), *args],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=2,
                ).stdout.strip()

            self.commit = git("rev-parse", "HEAD")
            self.commit_short = self.commit[:7]
            self.version = self.commit_short
            self.commit_time = git("show", "-s", "--format=%cI", "HEAD")
            self.dirty = bool(git("status", "--porcelain"))
            self.source = "git-worktree"
        except (OSError, subprocess.SubprocessError, ValueError):
            # No git CLI available (Windows) or not a checkout: stay "unknown".
            pass

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "commit": self.commit,
            "commit_short": self.commit_short,
            "commit_time": self.commit_time,
            "source": self.source,
            "dirty": self.dirty,
            "base_url": self.base_url,
        }


BUILD_INFO = _BuildInfo()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

# Client assets live outside the backend package (repo split: client/).
# `CLIENT_UI_DIR` keeps the boundary explicit; override for deployments that
# serve a built bundle from a CDN or a mounted volume.
UI_DIR = Path(os.getenv("CLIENT_UI_DIR", "") or Path(__file__).resolve().parents[2] / "client" / "ui")
CHAT_HTML = UI_DIR / "chat.html"
APPROVE_HTML = UI_DIR / "approve.html"


def _include_app_routes(
    target: FastAPI, source: FastAPI, *, allowed_prefixes: tuple[str, ...]
) -> None:
    """Mount non-root domain routes from a standalone FastAPI service onto the monolith."""
    for route in source.routes:
        path = getattr(route, "path", "")
        if any(path == p or path.startswith(p) for p in allowed_prefixes):
            target.router.routes.append(route)


@asynccontextmanager
async def _monolith_lifespan(app: FastAPI):
    async with telegram_service.polling_lifespan():
        yield


def create_monolith_app() -> FastAPI:
    monolith = FastAPI(
        title="1nabiji — Unified Mandate-Guarded Grocery Agent",
        description=(
            "Modular monolith combining Store (Wolt + 2Nabiji + UCP + MCP), "
            "Policy & Guard Firewall (Ed25519 AP2 + NBG FX + Guard LLM + SHA-256 Audit), "
            "Payment Rail 1 (Live Flitt GEL + TBC Sandbox), Stage 5 LangGraph Dual-LLM & "
            "Vision Agent, Voice Gateway (Whisper + ElevenLabs eleven_v4), Telegram Biometry "
            "HITL channel, and /chat + /approve UIs."
        ),
        version=BUILD_INFO.version,
        lifespan=_monolith_lifespan,
    )
    # Public-deployment guard: optional basic auth + per-IP rate limit.
    # Exempts /health and the Telegram callback paths (see security.py).
    from app.security import install as install_access_guard

    install_access_guard(monolith)

    monolith.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Static thumbs for Merchant
    merchant_settings.thumbs_dir.mkdir(parents=True, exist_ok=True)
    monolith.mount(
        "/thumbs",
        StaticFiles(directory=str(merchant_settings.thumbs_dir)),
        name="thumbs",
    )

    # Client JS modules (api.js, voice.js) served from the client tree.
    # Caddy serves this path directly in production; this mount keeps `uvicorn`
    # standalone (and tests) working without a reverse proxy.
    _static_dir = UI_DIR / "static"
    if _static_dir.is_dir():
        monolith.mount(
            "/static",
            StaticFiles(directory=str(_static_dir)),
            name="client-static",
        )

    # Core microservice domain routers
    _include_app_routes(
        monolith,
        merchant_main.app,
        allowed_prefixes=("/wolt", "/ucp", "/mcp", "/cache"),
    )
    _include_app_routes(
        monolith,
        guard_main.app,
        allowed_prefixes=("/guard",),
    )
    _include_app_routes(
        monolith,
        payment_main.app,
        allowed_prefixes=("/payment",),
    )
    monolith.include_router(policy_router)
    monolith.include_router(agent_main.router)
    from app.orders import router as orders_router

    monolith.include_router(orders_router)

    # Unified `app/*` contract facades & channels
    monolith.include_router(store_contract_router)
    monolith.include_router(policy_contract_router)
    monolith.include_router(payment_contract_router)
    monolith.include_router(agent_contract_router)
    monolith.include_router(voice_router)
    monolith.include_router(telegram_router)
    monolith.include_router(solana_router.router)

    # Wire Solana Devnet Rail 2 -> live NBG FX + Guard Audit Log + Emergency Freeze check
    async def _nbg_fx_for_solana() -> dict[str, Any]:
        q = await guard_main.firewall.fx.get_quote()
        return q.model_dump()

    solana_router.service.fx_provider = _nbg_fx_for_solana
    solana_router.service.audit_hook = (
        lambda actor, action, decision, details: guard_main.firewall.db.append_audit(
            actor=actor, action=action, decision=decision, details=details
        )
    )
    guard_main.firewall.solana_allowance_checker = (
        lambda req_usdc: solana_router.service.delegate_view().check_allowance(req_usdc)
    )
    payment_main.service.solana_delegate = solana_router.service.delegate_view()
    payment_main.service.solana_refund_executor = solana_router.service.execute_escrow_refund
    merchant_main.ucp_service.escrow_target_provider = (
        lambda: solana_router.service.delegate_view().get_escrow_target()
    )

    # Wire internal zero-bypass ASGITransport bridges (Agent STILL never touches Payment).
    # Stamp an unforgeable ASGI scope flag so outer BasicAuth / IP rate-limiting
    # middleware does not 401/429 in-process service-to-service calls.
    async def _internal_asgi_app(scope, receive, send):
        internal_scope = dict(scope)
        internal_scope["internal_monolith_call"] = True
        await monolith(internal_scope, receive, send)

    transport = httpx.ASGITransport(app=_internal_asgi_app)
    guard_main.firewall.merchant = MerchantVerificationClient(
        base_url="http://monolith.local",
        transport=transport,
    )
    payment_main.service.clients = GuardAndMerchantClient(
        guard_base_url="http://monolith.local",
        merchant_base_url="http://monolith.local",
        guard_transport=transport,
        merchant_transport=transport,
    )
    policy_orchestrator.guard_transport = transport
    policy_orchestrator.payment_transport = transport
    policy_orchestrator.register_hitl_notifier(notify_hitl_pending)

    agent_main.planner.clients.merchant_base_url = "http://monolith.local"
    agent_main.planner.clients.policy_base_url = "http://monolith.local"
    agent_main.planner.clients.merchant_transport = transport
    agent_main.planner.clients.policy_transport = transport

    @monolith.get("/health")
    async def monolith_health() -> dict[str, Any]:
        return {
            "ok": True,
            **BUILD_INFO.as_dict(),
            "mode": "modular_monolith",
            "modules": [
                "store",
                "policy_guard",
                "payment_flitt_tbc",
                "solana_devnet_rail",
                "agent_stage5_langgraph",
                "voice_whisper_elevenlabs",
                "telegram_biometry",
                "ui",
            ],
            "agent_llm_configured": agent_main.planner.has_valid_key,
            "agent_model": agent_main.planner.model,
            "agent_profile": agent_main.planner.llm_profile,
            "guard_llm_configured": guard_main.firewall.llm.has_valid_key,
            "flitt_enabled": payment_main.service.tbc.flitt.is_configured,
            "solana_mode": solana_router.service.mode,
            "audit_chain": guard_main.firewall.db.verify_audit_chain(),
        }

    @monolith.get("/dev", include_in_schema=False)
    async def dev_index() -> HTMLResponse:
        """Developer console index (moved off / — the product UI owns the root)."""
        return HTMLResponse(
            """
            <!DOCTYPE html><html><head><meta charset="utf-8"><title>1nabiji — dev</title>
            <style>body{font-family:Inter,system-ui,sans-serif;background:#0b1020;color:#eef3ff;padding:40px;max-width:820px;margin:auto}
            a{color:#38bdf8;text-decoration:none;font-weight:600} .card{background:#131b31;border:1px solid #2a375c;border-radius:12px;padding:18px;margin:12px 0}</style>
            </head><body>
            <h1>🛡️ 1nabiji — Unified Modular Monolith</h1>
            <div class="card">Build: <b>" + BUILD_INFO.version + "</b> (" + BUILD_INFO.source + ") · " + BUILD_INFO.base_url + " · <a href="/health">/health</a></div>
            <div class="card"><a href="/">🛒 / — New client GUI (parent chat + /family dashboard)</a></div>
            <div class="card"><a href="/chat">🛒 /chat — Legacy rich chat (vision refund, STT controls)</a></div>
            <div class="card"><a href="/approve">👨‍👩‍👧 /approve — Family AP2 Mandates, HITL Approval &amp; Audit Log</a></div>
            <div class="card"><a href="/api/channels/telegram/biometry">👆 /api/channels/telegram/biometry — Telegram Fingerprint Mini App</a></div>
            <div class="card">Consoles: <a href="/store/ui">/store/ui</a> • <a href="/policy/ui">/policy/ui</a> • <a href="/payment/ui">/payment/ui</a> • <a href="/docs">/docs</a></div>
            </body></html>
            """
        )

    # --- password gate (no JavaScript, no browser popup) -------------------
    # The middleware redirects unauthenticated navigations here; /login and
    # /unlock are exempt so they stay reachable. The cookie is signed with a key
    # derived from FRONT_PASS (see app/security.py).
    from fastapi import Form
    from fastapi.responses import RedirectResponse

    from app.security import COOKIE_NAME, access_cookie_valid, make_access_cookie

    def _login_page(next_url: str = "/", error: str = "") -> HTMLResponse:
        html = (UI_DIR / "login.html").read_text(encoding="utf-8")
        err = f'<div class="err">{error}</div>' if error else ""
        # Only same-site relative targets are allowed, so `next` cannot be used
        # as an open redirect.
        safe_next = next_url if next_url.startswith("/") and not next_url.startswith("//") else "/"
        html = html.replace("{{NEXT}}", safe_next).replace("{{ERROR}}", err)
        return HTMLResponse(html)

    @monolith.get("/login", include_in_schema=False)
    async def login_page(next: str = "/", error: str = "") -> HTMLResponse:
        return _login_page(next, error)

    @monolith.post("/unlock", include_in_schema=False)
    async def unlock(request: Request, password: str = Form(""), next: str = Form("/")):
        import os as _os
        import secrets as _secrets

        expected = _os.getenv("FRONT_PASS", "") or _os.getenv("BASIC_AUTH_PASS", "")
        if not expected or not _secrets.compare_digest(password, expected):
            return _login_page(next, "Wrong password. Try again.")
        target = next if next.startswith("/") and not next.startswith("//") else "/"
        forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        is_https = request.url.scheme == "https" or forwarded_proto == "https"
        resp = RedirectResponse(target, status_code=303)
        resp.set_cookie(
            COOKIE_NAME,
            make_access_cookie(),
            max_age=7 * 24 * 3600,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )
        return resp

    @monolith.get("/logout", include_in_schema=False)
    async def logout() -> RedirectResponse:
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(COOKIE_NAME, path="/")
        return resp

    @monolith.get("/", include_in_schema=False)
    async def ui_root() -> FileResponse:
        """Client GUI: the parent shopping chat is the product entry point."""
        return FileResponse(UI_DIR / "index.html")

    @monolith.get("/family", include_in_schema=False)
    async def ui_family() -> FileResponse:
        """Family dashboard: limits, categories, shops, orders, approvals, card."""
        return FileResponse(UI_DIR / "family.html")

    @monolith.get("/chat", include_in_schema=False)
    async def ui_chat() -> FileResponse:
        return FileResponse(CHAT_HTML)

    @monolith.get("/approve", include_in_schema=False)
    async def ui_approve() -> FileResponse:
        return FileResponse(APPROVE_HTML)

    @monolith.get("/store/ui", include_in_schema=False)
    async def ui_store() -> FileResponse:
        return FileResponse(merchant_main.STATIC_UI)

    @monolith.get("/policy/ui", include_in_schema=False)
    async def ui_policy() -> FileResponse:
        return FileResponse(guard_main.STATIC_UI)

    @monolith.get("/payment/ui", include_in_schema=False)
    async def ui_payment() -> FileResponse:
        return FileResponse(payment_main.STATIC_UI)

    return monolith


app = create_monolith_app()

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)
