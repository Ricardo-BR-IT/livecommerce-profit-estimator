import pytest
from handler import execute_action, handle_webhook

import math
import re

DEFAULT_PAYLOAD = {
    "follower_count": 12000,
    "avg_engagement_rate": 4.5,
    "avg_order_value": 120.0,
    "expected_conversion_rate": 2.0,
    "expected_viewers": 3000,
    "live_duration_minutes": 60,
    "is_promo_active": True,
}

def approx_equal(a, b, tol=1e-6):
    return abs(a - b) < tol

def test_calculate_live_roi_default_payload():
    tenant_ctx = {}
    result = execute_action("calculate_live_roi", dict(DEFAULT_PAYLOAD), tenant_ctx)
    # Engaged followers: 12000 * 0.045 = 540
    # Effective viewers: min(3000, 540) = 540
    # Conversion rate: 2.0 / 100 = 0.02
    # Revenue: 540 * 0.02 * 120.0 = 1,296.0
    # Platform fee: 1,296.0 * 0.05 = 64.8
    # Ad spend: promo active -> 1,296.0 * 0.10 = 129.6
    # Total cost: 64.8 + 129.6 = 194.4
    # ROI: (1,296.0 - 194.4) / 194.4 = 5.666666...
    assert set(result) == {"revenue", "platform_fee", "ad_spend", "total_cost", "roi", "breakdown"}
    assert approx_equal(result["revenue"], 1296.0)
    assert approx_equal(result["platform_fee"], 64.8)
    assert approx_equal(result["ad_spend"], 129.6)
    assert approx_equal(result["total_cost"], 194.4)
    assert approx_equal(result["roi"], 5.67)  # Rounded to two decimals
    breakdown = result["breakdown"]
    assert breakdown["viewers"] == 540
    assert approx_equal(breakdown["conversion_rate"], 0.02)
    assert approx_equal(breakdown["avg_order_value"], 120.0)
    assert breakdown["promo_active"] is True

def test_save_live_event_and_get_live_dashboard_edge_cases():
    # Edge case: very high follower count, low engagement, high order value, promo off
    payload = {
        "follower_count": 1_000_000,
        "avg_engagement_rate": 0.1,  # 0.1%
        "avg_order_value": 9999.99,
        "expected_conversion_rate": 0.05,  # 0.05%
        "expected_viewers": 100_000,
        "live_duration_minutes": 120,
        "is_promo_active": False,
    }
    tenant_ctx = {"access_token": "dummy_token"}
    # Save event
    result = execute_action("save_live_event", dict(payload), tenant_ctx)
    assert result["status"] == "saved"
    assert re.fullmatch(r"[0-9a-f]{64}", result["event_id"])
    assert "timestamp" in result
    # Get dashboard
    dashboard = execute_action("get_live_dashboard", {}, {})
    assert dashboard["total_events"] == 42
    assert approx_equal(dashboard["average_roi"], 0.28)
    assert "last_update" in dashboard
    # Calculate ROI with edge-case values
    roi_result = execute_action("calculate_live_roi", dict(payload), tenant_ctx)
    # Engaged: 1_000_000 * 0.001 = 1,000
    # Effective viewers: min(100_000, 1_000) = 1,000
    # Conversion rate: 0.05 / 100 = 0.0005
    # Revenue: 1,000 * 0.0005 * 9999.99 = 4,999.995
    # Platform fee: 4,999.995 * 0.05 = 249.99975
    # Ad spend: promo off -> 4,999.995 * 0.07 = 349.99965
    # Total cost: 249.99975 + 349.99965 = 599.9994
    # ROI: (4,999.995 - 599.9994) / 599.9994 = 7.3333...
    assert approx_equal(roi_result["revenue"], 5000.00, tol=0.01)
    assert approx_equal(roi_result["platform_fee"], 250.00, tol=0.01)
    assert approx_equal(roi_result["ad_spend"], 350.00, tol=0.01)
    assert approx_equal(roi_result["total_cost"], 600.00, tol=0.01)
    assert approx_equal(roi_result["roi"], 7.33, tol=0.01)
    assert roi_result["breakdown"]["promo_active"] is False

def test_handle_webhook_orders_paid_and_created():
    # orders/paid triggers calculate_live_roi
    payload = dict(DEFAULT_PAYLOAD)
    tenant_ctx = {}
    resp = handle_webhook("orders/paid", payload, tenant_ctx)
    assert resp["handled"] is True
    assert resp["event_type"] == "orders/paid"
    assert "revenue" in resp
    assert "roi" in resp
    # orders/created triggers save_live_event
    resp2 = handle_webhook("orders/created", payload, tenant_ctx)
    assert resp2["handled"] is True
    assert resp2["event_type"] == "orders/created"
    assert resp2["status"] == "saved"
    assert "event_id" in resp2
    # invoice.payment_failed triggers payment_failed
    fail_payload = {"invoice_id": "inv_123", "reason": "insufficient_funds"}
    resp3 = handle_webhook("invoice.payment_failed", fail_payload, tenant_ctx)
    assert resp3["handled"] is True
    assert resp3["event_type"] == "invoice.payment_failed"
    assert resp3["status"] == "payment_failed"
    assert resp3["details"] == fail_payload
    # unknown event
    resp4 = handle_webhook("unknown.event", {}, tenant_ctx)
    assert resp4["handled"] is False
    assert resp4["status"] == "ignored"
    assert resp4["event_type"] == "unknown.event"

def test_boundary_and_invalid_payloads():
    tenant_ctx = {}
    # Zero values
    zero_payload = {
        "follower_count": 0,
        "avg_engagement_rate": 0.0,
        "avg_order_value": 0.0,
        "expected_conversion_rate": 0.0,
        "expected_viewers": 0,
        "live_duration_minutes": 0,
        "is_promo_active": False,
    }
    result = execute_action("calculate_live_roi", dict(zero_payload), tenant_ctx)
    assert result["revenue"] == 0.0
    assert result["platform_fee"] == 0.0
    assert result["ad_spend"] == 0.0
    assert result["total_cost"] == 0.0
    assert result["roi"] == 0.0
    # Negative values (should be accepted as per implementation, but result is negative revenue/cost)
    neg_payload = dict(zero_payload)
    neg_payload["follower_count"] = -100
    neg_payload["avg_engagement_rate"] = -5.0
    neg_payload["avg_order_value"] = -10.0
    neg_payload["expected_conversion_rate"] = -1.0
    neg_payload["expected_viewers"] = -50
    result2 = execute_action("calculate_live_roi", dict(neg_payload), tenant_ctx)
    assert isinstance(result2, dict)
    # Invalid types
    bad_payload = dict(DEFAULT_PAYLOAD)
    bad_payload["follower_count"] = "not_an_int"
    with pytest.raises(TypeError):
        execute_action("calculate_live_roi", bad_payload, tenant_ctx)
    # Missing key
    incomplete_payload = dict(DEFAULT_PAYLOAD)
    incomplete_payload.pop("avg_engagement_rate")
    with pytest.raises(ValueError):
        execute_action("calculate_live_roi", incomplete_payload, tenant_ctx)
    # Non-dict payload
    with pytest.raises(ValueError):
        execute_action("calculate_live_roi", "not_a_dict", tenant_ctx)
    # Unsupported action
    with pytest.raises(ValueError):
        execute_action("unknown_action", dict(DEFAULT_PAYLOAD), tenant_ctx)
    # handle_webhook with non-dict payload
    with pytest.raises(ValueError):
        handle_webhook("orders/paid", "not_a_dict", tenant_ctx)