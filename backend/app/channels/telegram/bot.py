from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

from dotenv import load_dotenv
from fastapi import HTTPException
from pydantic import BaseModel

# Repo split: this file is backend/app/channels/telegram/bot.py, so the repo
# root is four levels up. Probe upward for the .env so the module also works
# from a nested checkout or a copied deployment.
_HERE = Path(__file__).resolve()
ROOT_DIR = next(
    (p for p in (_HERE.parents[4], _HERE.parents[3], _HERE.parents[2]) if (p / ".env").exists()),
    _HERE.parents[4],
)
load_dotenv(ROOT_DIR / ".env", override=False)

CHANNEL_DIR = Path(__file__).resolve().parent
# Mini App HTML lives in the client tree (repo split: client/mini-apps/telegram).
# Falls back to a local copy if the client bundle is not mounted.
STATIC_INDEX = Path(
    os.getenv("CLIENT_MINIAPP_DIR", "")
    or Path(__file__).resolve().parents[4] / "client" / "mini-apps" / "telegram"
) / "index.html"
TUNNEL_URL_PATTERN = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")

logger = logging.getLogger("1nabiji.telegram")

RUNTIME_WEBAPP_URL: str = ""
_BOT_INSTANCE: Any = None


def get_bot_token() -> str:
    return os.getenv("BOT_TOKEN", "").strip()


def get_family_chat_id() -> str:
    return os.getenv("TELEGRAM_FAMILY_CHAT_ID", "").strip()


def get_webapp_url() -> str:
    return os.getenv("WEBAPP_URL", "").strip() or RUNTIME_WEBAPP_URL


def get_bot():
    global _BOT_INSTANCE
    token = get_bot_token()
    if not token:
        return None
    if _BOT_INSTANCE is None:
        from aiogram import Bot
        from aiogram.client.default import DefaultBotProperties
        from aiogram.enums import ParseMode

        _BOT_INSTANCE = Bot(
            token=token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
    return _BOT_INSTANCE


def find_cloudflared() -> str | None:
    local_bin = CHANNEL_DIR / "cloudflared.exe"
    if local_bin.exists():
        return str(local_bin)
    return shutil.which("cloudflared")


#: How long a Mini App session may be used after Telegram signed it.
MAX_INIT_DATA_AGE_SEC = 600


def _max_init_data_age() -> int:
    try:
        return int(os.getenv("TELEGRAM_INITDATA_MAX_AGE_SEC", "") or MAX_INIT_DATA_AGE_SEC)
    except ValueError:
        return MAX_INIT_DATA_AGE_SEC


def verify_telegram_init_data(
    init_data: str, bot_token: str, *, max_age_sec: int | None = None
) -> dict[str, Any] | None:
    """Validate Telegram Mini App initData via HMAC-SHA256, and that it is fresh.

    The signature proves Telegram made the statement; `auth_date` says when. A
    captured initData replayed hours later would otherwise approve somebody
    else's purchase — the webhook that reports a fingerprint is reachable
    without the family password, by design, so freshness is the only thing
    standing between a leaked credential and a released payment.
    """
    if not init_data or not bot_token:
        return None

    parsed: dict[str, Any] = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(
        f"{k}={v}" for k, v in sorted(parsed.items(), key=lambda item: item[0])
    )
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
    ).digest()
    calculated_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        return None

    if "user" in parsed:
        try:
            parsed["user"] = json.loads(parsed["user"])
        except json.JSONDecodeError:
            return None

    try:
        auth_date = int(parsed.get("auth_date") or 0)
    except (TypeError, ValueError):
        return None
    now = int(time.time())
    age_limit = _max_init_data_age() if max_age_sec is None else max_age_sec
    if auth_date == 0 or now - auth_date > age_limit or auth_date - now > 60:
        return None

    return parsed


class VerifyBiometricRequest(BaseModel):
    initData: str = ""
    verified: bool
    biometricType: str = "unknown"
    detail: str = ""
    hitlId: str = ""


async def handle_biometric_verify(
    payload: VerifyBiometricRequest,
    *,
    bot_token_override: str | None = None,
) -> dict[str, Any]:
    token = bot_token_override if bot_token_override is not None else get_bot_token()
    validated: dict[str, Any] | None = None
    if payload.initData:
        if not token:
            raise HTTPException(
                status_code=503,
                detail="BOT_TOKEN not configured to verify Telegram initData",
            )
        validated = verify_telegram_init_data(payload.initData, token)
        if validated is None:
            raise HTTPException(
                status_code=403, detail="Invalid Telegram initData signature"
            )

    # Diagnostics: without this we cannot tell a device limitation from a
    # signature rejection. Never logs initData (it is a credential).
    logger.info(
        "biometric verify: verified=%s type=%s hitl=%s initData=%s detail=%r",
        payload.verified,
        payload.biometricType,
        payload.hitlId or "-",
        "present" if payload.initData else "MISSING",
        (payload.detail or "")[:200],
    )

    status = "confirmed" if payload.verified else "denied"
    user_id = None
    if validated and isinstance(validated.get("user"), dict):
        user_id = validated["user"].get("id")

    policy_decision: str | None = None
    payment_status: str | None = None
    pay_id: str | None = None

    # Bridge Telegram Biometry directly to Policy Orchestrator when hitlId is present
    if payload.hitlId:
        from app.policy.orchestrator import PolicyHITLApproveRequest, orchestrator
        from guard import proof as approval_proof

        # A proof exists only when this request carried an initData signature the
        # server checked: that is what a fingerprint looks like from here. No
        # signature, no proof, and the guard refuses anything above the limit —
        # a body that merely says "verified": true is worth nothing.
        proof = ""
        if payload.verified and validated is not None:
            try:
                proof = approval_proof.issue(
                    payload.hitlId, issuer=f"telegram:{user_id or 'family'}"
                )
            except RuntimeError as exc:  # secret not configured
                logger.warning("cannot mint an approval proof: %s", exc)

        res = await orchestrator.approve_hitl_and_execute(
            payload.hitlId,
            PolicyHITLApproveRequest(
                approve=payload.verified,
                decided_by=f"telegram:{user_id or 'family'}",
                note=f"Telegram {payload.biometricType} check",
                approval_proof=proof,
            ),
        )
        policy_decision = res.get("decision")
        pay = res.get("payment") or {}
        payment_status = pay.get("status")
        pay_id = pay.get("pay_id")

    bot = get_bot()
    if bot and user_id:
        if payload.verified:
            extra = (
                f"\nOrder <code>{payload.hitlId}</code>: {policy_decision} ({payment_status or 'ok'})"
                if payload.hitlId
                else ""
            )
            text = (
                "✅ <b>CONFIRMED</b>\n"
                f"Biometrics verified ({payload.biometricType}).{extra}"
            )
        else:
            reason = payload.detail or "The biometric check did not pass."
            text = f"❌ <b>NOT CONFIRMED</b>\n{reason}"
        try:
            await bot.send_message(chat_id=user_id, text=text)
        except Exception as exc:
            logger.warning("Failed to notify Telegram user %s: %s", user_id, exc)

    return {
        "ok": True,
        "verified": payload.verified,
        "status": status,
        "hitl_id": payload.hitlId or None,
        "policy_decision": policy_decision,
        "payment_status": payment_status,
        "pay_id": pay_id,
    }


async def notify_hitl_pending(hitl_id: str, total_gel: float, reason: str) -> None:
    """Send family Telegram notification with BiometricManager Mini App button when HITL triggers."""
    bot = get_bot()
    chat_id = get_family_chat_id()
    if not bot or not chat_id:
        return

    webapp_url = get_webapp_url()
    text = (
        f"🟡 <b>1nabiji — Family approval needed</b>\n"
        f"Request: <code>{hitl_id}</code>\n"
        f"Amount: <b>{total_gel:.2f} GEL</b>\n"
        f"Reason: {reason}"
    )
    reply_markup = None
    if webapp_url.startswith("https://"):
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

        sep = "&" if "?" in webapp_url else "?"
        deep_url = f"{webapp_url}{sep}hitl_id={hitl_id}&amount={total_gel:.2f}"
        reply_markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=f"👆 Approve with biometrics ({total_gel:.2f} GEL)",
                        web_app=WebAppInfo(url=deep_url),
                    )
                ]
            ]
        )
    try:
        await bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup)
    except Exception as exc:
        logger.warning("Failed to push Telegram HITL notification: %s", exc)
