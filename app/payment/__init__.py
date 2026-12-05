"""Module C: Payment Adapter (Live Flitt GEL + TBC Sandbox). Never imported by agent."""

from payment.main import app as payment_app, service as payment_service

__all__ = ["payment_app", "payment_service"]
