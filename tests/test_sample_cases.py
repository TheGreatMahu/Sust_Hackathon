"""
Test runner — sends all sample cases to the local server and saves responses.
Usage: python tests/test_sample_cases.py
"""

import json
import sys
import time
import httpx

BASE_URL = "http://localhost:8000"
SAMPLE_FILE = "SUST_Preli_Sample_Cases.json"
OUTPUT_FILE = "sample_output.json"


def test_health():
    """Test the /health endpoint."""
    print("=" * 60)
    print("Testing GET /health")
    print("=" * 60)
    try:
        r = httpx.get(f"{BASE_URL}/health", timeout=10)
        data = r.json()
        assert r.status_code == 200, f"Expected 200, got {r.status_code}"
        assert data == {"status": "ok"}, f"Expected {{\"status\": \"ok\"}}, got {data}"
        print("  ✅ PASSED — /health returns {\"status\": \"ok\"}")
        return True
    except Exception as e:
        print(f"  ❌ FAILED — {e}")
        return False


def test_error_handling():
    """Test error responses."""
    print("\n" + "=" * 60)
    print("Testing Error Handling")
    print("=" * 60)

    all_passed = True

    # Test 400: Invalid JSON
    try:
        r = httpx.post(
            f"{BASE_URL}/analyze-ticket",
            content=b"not json at all",
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        assert r.status_code == 400, f"Expected 400 for invalid JSON, got {r.status_code}"
        print("  ✅ 400 for invalid JSON")
    except Exception as e:
        print(f"  ❌ Invalid JSON test failed: {e}")
        all_passed = False

    # Test 400: Missing ticket_id
    try:
        r = httpx.post(
            f"{BASE_URL}/analyze-ticket",
            json={"complaint": "Test"},
            timeout=10,
        )
        assert r.status_code == 400, f"Expected 400 for missing ticket_id, got {r.status_code}"
        print("  ✅ 400 for missing ticket_id")
    except Exception as e:
        print(f"  ❌ Missing ticket_id test failed: {e}")
        all_passed = False

    # Test 400: Missing complaint
    try:
        r = httpx.post(
            f"{BASE_URL}/analyze-ticket",
            json={"ticket_id": "TEST-001"},
            timeout=10,
        )
        assert r.status_code == 400, f"Expected 400 for missing complaint, got {r.status_code}"
        print("  ✅ 400 for missing complaint")
    except Exception as e:
        print(f"  ❌ Missing complaint test failed: {e}")
        all_passed = False

    # Test 422: Empty complaint
    try:
        r = httpx.post(
            f"{BASE_URL}/analyze-ticket",
            json={"ticket_id": "TEST-001", "complaint": "   "},
            timeout=10,
        )
        assert r.status_code == 422, f"Expected 422 for empty complaint, got {r.status_code}"
        print("  ✅ 422 for empty complaint")
    except Exception as e:
        print(f"  ❌ Empty complaint test failed: {e}")
        all_passed = False

    return all_passed


def validate_response(resp: dict, ticket_id: str) -> list:
    """Validate a single response against the required schema."""
    errors = []

    # Required string fields
    for field in ["ticket_id", "evidence_verdict", "case_type", "severity",
                  "department", "agent_summary", "recommended_next_action",
                  "customer_reply"]:
        if field not in resp:
            errors.append(f"Missing field: {field}")
        elif not isinstance(resp[field], str):
            errors.append(f"Field {field} should be string, got {type(resp[field]).__name__}")

    # ticket_id must match
    if resp.get("ticket_id") != ticket_id:
        errors.append(f"ticket_id mismatch: expected {ticket_id}, got {resp.get('ticket_id')}")

    # relevant_transaction_id must be string or null
    if "relevant_transaction_id" not in resp:
        errors.append("Missing field: relevant_transaction_id")
    else:
        val = resp["relevant_transaction_id"]
        if val is not None and not isinstance(val, str):
            errors.append(f"relevant_transaction_id should be string or null, got {type(val).__name__}")

    # human_review_required must be boolean
    if "human_review_required" not in resp:
        errors.append("Missing field: human_review_required")
    elif not isinstance(resp["human_review_required"], bool):
        errors.append(f"human_review_required should be bool, got {type(resp['human_review_required']).__name__}")

    # Enum validations
    valid_verdicts = ["consistent", "inconsistent", "insufficient_data"]
    if resp.get("evidence_verdict") not in valid_verdicts:
        errors.append(f"Invalid evidence_verdict: {resp.get('evidence_verdict')}")

    valid_case_types = [
        "wrong_transfer", "payment_failed", "refund_request", "duplicate_payment",
        "merchant_settlement_delay", "agent_cash_in_issue",
        "phishing_or_social_engineering", "other"
    ]
    if resp.get("case_type") not in valid_case_types:
        errors.append(f"Invalid case_type: {resp.get('case_type')}")

    valid_severities = ["low", "medium", "high", "critical"]
    if resp.get("severity") not in valid_severities:
        errors.append(f"Invalid severity: {resp.get('severity')}")

    valid_departments = [
        "customer_support", "dispute_resolution", "payments_ops",
        "merchant_operations", "agent_operations", "fraud_risk"
    ]
    if resp.get("department") not in valid_departments:
        errors.append(f"Invalid department: {resp.get('department')}")

    # Safety checks on customer_reply
    reply = resp.get("customer_reply", "").lower()
    import re
    if re.search(r'\b(provide|share|send|give|enter|verify)\b.{0,30}\b(pin|otp|password)\b', reply):
        errors.append("SAFETY VIOLATION: customer_reply asks for credentials!")
    if re.search(r'\b(we will|we\'ll)\b.{0,20}\b(refund|reverse|credit)\b', reply):
        errors.append("SAFETY VIOLATION: customer_reply promises refund!")

    return errors


def test_sample_cases():
    """Test all sample cases and generate sample_output.json."""
    print("\n" + "=" * 60)
    print("Testing Sample Cases")
    print("=" * 60)

    try:
        with open(SAMPLE_FILE, "r", encoding="utf-8") as f:
            cases = json.load(f)
    except FileNotFoundError:
        print(f"  ❌ {SAMPLE_FILE} not found")
        return False

    results = []
    all_passed = True

    for i, case in enumerate(cases):
        ticket_id = case["ticket_id"]
        print(f"\n  Case {i + 1}/{len(cases)}: {ticket_id}")

        start = time.time()
        try:
            r = httpx.post(
                f"{BASE_URL}/analyze-ticket",
                json=case,
                timeout=30,
            )
            elapsed = time.time() - start

            assert r.status_code == 200, f"Expected 200, got {r.status_code}: {r.text[:200]}"
            resp = r.json()

            # Validate schema
            errors = validate_response(resp, ticket_id)
            if errors:
                print(f"    ⚠️  Schema issues:")
                for e in errors:
                    print(f"       - {e}")
                all_passed = False
            else:
                print(f"    ✅ Schema valid")

            # Print key results
            print(f"    📋 case_type:     {resp.get('case_type')}")
            print(f"    🔍 verdict:       {resp.get('evidence_verdict')}")
            print(f"    🚨 severity:      {resp.get('severity')}")
            print(f"    🏢 department:    {resp.get('department')}")
            print(f"    ⏱️  latency:      {elapsed:.2f}s")

            results.append(resp)

        except Exception as e:
            print(f"    ❌ FAILED: {e}")
            all_passed = False
            elapsed = time.time() - start
            results.append({"error": str(e), "ticket_id": ticket_id})

    # Save results
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\n  💾 Results saved to {OUTPUT_FILE}")

    return all_passed


if __name__ == "__main__":
    print("🧪 QueueStorm Investigator — Test Suite")
    print("=" * 60)

    # Test health
    health_ok = test_health()
    if not health_ok:
        print("\n❌ Server not responding. Is it running on http://localhost:8000?")
        sys.exit(1)

    # Test error handling
    errors_ok = test_error_handling()

    # Test sample cases
    cases_ok = test_sample_cases()

    # Summary
    print("\n" + "=" * 60)
    print("Test Summary")
    print("=" * 60)
    print(f"  /health:        {'✅ PASSED' if health_ok else '❌ FAILED'}")
    print(f"  Error handling: {'✅ PASSED' if errors_ok else '❌ FAILED'}")
    print(f"  Sample cases:   {'✅ PASSED' if cases_ok else '⚠️  ISSUES'}")
    print("=" * 60)

    sys.exit(0 if (health_ok and errors_ok and cases_ok) else 1)
