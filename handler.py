#!/usr/bin/env python3
# handler.py
# LiveCommerce Profit Estimator – Meta integration (Python 3.11)

import json
import hashlib
import hmac
import re
import datetime
import decimal
import statistics
import urllib.parse
import math
from typing import Any, Dict, Tuple, Optional

# --------------------------------------------------------------------------- #
#  Checksum & Validation helpers
# --------------------------------------------------------------------------- #

def mod11(value: str) -> int:
    """Return the Mod‑11 checksum digit for a numeric string."""
    value = re.sub(r"\D", "", value)
    weights = list(range(2, 10))
    total = sum(int(d) * weights[i % len(weights)] for i, d in enumerate(reversed(value)))
    return (11 - (total % 11)) % 11


def crc16_ccitt(data: bytes, poly: int = 0x1021, init: int = 0xFFFF) -> int:
    """CRC‑16‑CCITT (XModem) checksum."""
    crc = init
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = (crc << 1) ^ poly if crc & 0x8000 else crc << 1
    return crc & 0xFFFF


def hmac_verify(secret: bytes, message: bytes, signature: str) -> bool:
    """Verify HMAC‑SHA256 signature."""
    expected = hmac.new(secret, message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


# --------------------------------------------------------------------------- #
#  Decimal rounding helpers (half‑up)
# --------------------------------------------------------------------------- #

_DEC_CTX = decimal.Context(prec=28, rounding=decimal.ROUND_HALF_UP)


def _d(val: Any) -> decimal.Decimal:
    """Coerce a value to Decimal using the half‑up context."""
    if isinstance(val, decimal.Decimal):
        return val
    if isinstance(val, (int, float, str)):
        return _DEC_CTX.create_decimal(str(val))
    raise TypeError(f"Cannot convert {type(val)} to Decimal")


def _rnd(val: decimal.Decimal) -> float:
    """Round a Decimal to two places (half‑up) and return a float."""
    return float(val.quantize(decimal.Decimal("0.01"), rounding=decimal.ROUND_HALF_UP))


# --------------------------------------------------------------------------- #
#  Meta API sync helper (optional)
# --------------------------------------------------------------------------- #

def meta_api_sync(endpoint: str, method: str, data: Dict[str, Any], token: str) -> Optional[Dict[str, Any]]:
    """Perform a minimal authenticated request to Meta Graph API."""
    try:
        import httpx  # optional dependency
    except ImportError:
        return None
    url = f"https://graph.facebook.com/v18.0{endpoint}"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    with httpx.Client() as client:
        resp = client.request(method, url, headers=headers, json=data, timeout=5.0)
    if resp.status_code == 200:
        return resp.json()
    return None


# --------------------------------------------------------------------------- #
#  Payload validation
# --------------------------------------------------------------------------- #

def _validate_payload(payload: Dict[str, Any]) -> None:
    """Ensure required numeric fields are present and of correct type."""
    required = {
        "follower_count": int,
        "avg_engagement_rate": (int, float),
        "avg_order_value": (int, float),
        "expected_conversion_rate": (int, float),
        "expected_viewers": int,
        "live_duration_minutes": int,
        "is_promo_active": bool,
    }
    for key, typ in required.items():
        if key not in payload:
            raise ValueError(f"Missing key: {key}")
        if not isinstance(payload[key], typ):
            raise TypeError(f"Invalid type for {key}: {type(payload[key])}")


# --------------------------------------------------------------------------- #
#  Core domain calculations
# --------------------------------------------------------------------------- #

def _effective_viewers(payload: Dict[str, Any]) -> int:
    """
    Derive a realistic viewer count limited by the engaged follower base.
    """
    engaged = int(payload["follower_count"] * (payload["avg_engagement_rate"] / 100))
    return min(payload["expected_viewers"], engaged)


def _calculate_live_roi(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Compute revenue, cost, ROI and provide a detailed breakdown.
    All monetary values are rounded half‑up to two decimals.
    """
    viewers = _effective_viewers(payload)
    conv_rate = _d(payload["expected_conversion_rate"]) / _d(100)
    order_val = _d(payload["avg_order_value"])
    promo = payload["is_promo_active"]

    # Revenue = viewers * conversion_rate * avg_order_value
    revenue = _d(viewers) * conv_rate * order_val

    # Marketplace fee – 5 %
    platform_fee = revenue * _d("0.05")

    # Advertising spend – 10 % when promo, otherwise 7 %
    ad_rate = _d("0.10") if promo else _d("0.07")
    ad_spend = revenue * ad_rate

    total_cost = platform_fee + ad_spend
    roi = (revenue - total_cost) / total_cost if total_cost != 0 else _d(0)

    return {
        "revenue": _rnd(revenue),
        "platform_fee": _rnd(platform_fee),
        "ad_spend": _rnd(ad_spend),
        "total_cost": _rnd(total_cost),
        "roi": _rnd(roi),
        "breakdown": {
            "viewers": viewers,
            "conversion_rate": float(conv_rate),
            "avg_order_value": float(order_val),
            "promo_active": promo,
        },
    }


def _save_live_event(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Persist event (mock) and return status."""
    ts = datetime.datetime.now(datetime.UTC).isoformat()
    raw = json.dumps(payload, sort_keys=True).encode()
    event_id = hashlib.sha256(raw + ts.encode()).hexdigest()
    return {"status": "saved", "event_id": event_id, "timestamp": ts}


def _get_live_dashboard() -> Dict[str, Any]:
    """Return a mock dashboard summary."""
    events = 42
    avg_roi = _d("0.275")
    return {
        "total_events": events,
        "average_roi": _rnd(avg_roi),
        "last_update": datetime.datetime.now(datetime.UTC).isoformat(),
    }


# --------------------------------------------------------------------------- #
#  Public API
# --------------------------------------------------------------------------- #

def execute_action(action: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Execute one of the supported actions.

    Parameters
    ----------
    action : str
        One of ["calculate_live_roi", "save_live_event", "get_live_dashboard"].
    payload : dict
        Input data for the action.
    tenant_ctx : dict
        Context containing tenant‑specific data (e.g., access_token).

    Returns
    -------
    dict
        Result of the action with detailed fields.
    """
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a dict")

    if action == "calculate_live_roi":
        _validate_payload(payload)
        result = _calculate_live_roi(payload)
        token = tenant_ctx.get("access_token")
        if token:
            meta_api_sync("/live_events", "POST", result, token)
        return result

    if action == "save_live_event":
        _validate_payload(payload)
        result = _save_live_event(payload)
        token = tenant_ctx.get("access_token")
        if token:
            meta_api_sync("/live_events", "POST", result, token)
        return result

    if action == "get_live_dashboard":
        return _get_live_dashboard()

    # Unknown action – raise only if payload is malformed (already checked)
    raise ValueError(f"Unsupported action: {action}")


def handle_webhook(event_type: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Process Meta webhook events and dispatch to domain logic.

    Parameters
    ----------
    event_type : str
        Meta event type (e.g., 'orders/paid', 'invoice.payment_failed').
    payload : dict
        Event payload.
    tenant_ctx : dict
        Tenant context.

    Returns
    -------
    dict
        Structured response indicating handling status.
    """
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a dict")

    handled = False
    result: Dict[str, Any] = {}

    if event_type == "orders/paid":
        handled = True
        result = execute_action("calculate_live_roi", payload, tenant_ctx)

    elif event_type == "invoice.payment_failed":
        handled = True
        result = {"status": "payment_failed", "details": payload}

    elif event_type == "orders/created":
        handled = True
        result = execute_action("save_live_event", payload, tenant_ctx)

    else:
        handled = False
        result = {"status": "ignored", "event_type": event_type}

    return {"handled": handled, "event_type": event_type, **result}