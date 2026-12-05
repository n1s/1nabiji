from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv
from pydantic import BaseModel

PAYMENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = PAYMENT_DIR.parent
load_dotenv(ROOT_DIR / ".env", override=False)


class PaymentSettings(BaseModel):
    host: str = os.getenv("PAYMENT_HOST", "0.0.0.0")
    port: int = int(os.getenv("PAYMENT_PORT", "8005"))

    guard_base_url: str = os.getenv(
        "GUARD_BASE_URL", "http://127.0.0.1:8004"
    ).rstrip("/")
    merchant_base_url: str = os.getenv(
        "MERCHANT_BASE_URL", "http://127.0.0.1:8003"
    ).rstrip("/")
    db_path: Path = Path(
        os.getenv("PAYMENT_DB_PATH", str(PAYMENT_DIR / "payment_tbc.db"))
    )

    # TBC Developer Portal App Key & Secret
    tbc_api_key: str = os.getenv("TBC_API_KEY", "").strip()
    tbc_app_secret: str = os.getenv("TBC_APP_SECRET", "").strip()
    tbc_base_url: str = os.getenv(
        "TBC_BASE_URL", "https://test-api.tbcbank.ge"
    ).rstrip("/")
    tbc_tpay_base_url: str = os.getenv(
        "TBC_TPAY_BASE_URL", "https://api.tbcbank.ge"
    ).rstrip("/")

    # Optional TBC E-Commerce Merchant credentials (from ecom.tbcpayments.ge)
    tbc_client_id: str = os.getenv("TBC_CLIENT_ID", "").strip()
    tbc_client_secret: str = os.getenv("TBC_CLIENT_SECRET", "").strip()

    tbc_callback_secret: str = os.getenv(
        "TBC_CALLBACK_SECRET", "zaricart-tbc-callback-secret-2026"
    )
    default_rec_id: str = os.getenv("TBC_DEFAULT_REC_ID", "rec_tbc_family_4421")
    async_settle_delay_sec: float = float(
        os.getenv("PAYMENT_ASYNC_SETTLE_DELAY_SEC", "0.25")
    )


settings = PaymentSettings()
