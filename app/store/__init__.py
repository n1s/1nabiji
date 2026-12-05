"""Module A: Store adapter exposing Merchant Wolt + 2Nabiji + UCP + MCP."""

from merchant.main import app as merchant_app, cache, mcp_server, ucp_service, wolt_client

__all__ = ["merchant_app", "cache", "mcp_server", "ucp_service", "wolt_client"]
