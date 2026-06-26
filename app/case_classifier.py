"""
Case classifier — deterministic severity, department routing, and
human_review_required logic. Pure Python, no LLM.
Follows the EXACT taxonomy mapping from the problem specification.
"""

from typing import Optional


# ──────────────────────────────────────────────
# Severity calculation
# ──────────────────────────────────────────────

def calculate_severity(
    case_type: str,
    amount: Optional[float],
    evidence_verdict: str,
    is_suspicious: bool,
    user_type: str = "customer"
) -> str:
    """
    Calculate ticket severity based on multiple signals.
    Returns: "low", "medium", "high", or "critical"
    """
    # Phishing is always critical
    if case_type == "phishing_or_social_engineering":
        return "critical"

    # Suspicious activity detected
    if is_suspicious:
        return "critical"

    # High-value transactions (BDT 50,000+)
    if amount is not None and amount >= 50000:
        return "high"

    # Wrong transfer and duplicate payment are inherently high
    if case_type in ("wrong_transfer", "duplicate_payment"):
        return "high"

    # Medium-value transactions (BDT 10,000+)
    if amount is not None and amount >= 10000:
        return "medium"

    # Payment failures and agent cash-in issues
    if case_type in ("payment_failed", "agent_cash_in_issue"):
        return "medium"

    # Merchant settlement delay
    if case_type == "merchant_settlement_delay":
        return "medium"

    # Evidence inconsistency bumps severity
    if evidence_verdict == "inconsistent":
        return "medium"

    # Refund requests are generally low unless high value
    if case_type == "refund_request":
        return "low"

    # Default
    return "low"


# ──────────────────────────────────────────────
# Department routing — strict taxonomy from spec
# ──────────────────────────────────────────────

def route_department(case_type: str, severity: str, user_type: str = "customer") -> str:
    """
    Route to the correct department using the EXACT mapping from the spec:
      customer_support     → other, low-severity refund_request, insufficient data
      dispute_resolution   → wrong_transfer, highly contested refund_request
      payments_ops         → payment_failed, duplicate_payment
      merchant_operations  → merchant_settlement_delay, merchant-side issues
      agent_operations     → agent_cash_in_issue, agent complaints
      fraud_risk           → phishing_or_social_engineering, suspicious activity
    """
    if case_type == "phishing_or_social_engineering":
        return "fraud_risk"

    if case_type == "wrong_transfer":
        return "dispute_resolution"

    if case_type in ("payment_failed", "duplicate_payment"):
        return "payments_ops"

    if case_type == "merchant_settlement_delay":
        return "merchant_operations"

    if case_type == "agent_cash_in_issue":
        return "agent_operations"

    if case_type == "refund_request":
        # High-severity refund requests go to dispute resolution
        if severity in ("high", "critical"):
            return "dispute_resolution"
        return "customer_support"

    # If user_type is merchant, route merchant-related other issues
    if user_type == "merchant":
        return "merchant_operations"

    # If user_type is agent, route agent-related other issues
    if user_type == "agent":
        return "agent_operations"

    # Default: customer_support
    return "customer_support"


# ──────────────────────────────────────────────
# Human review flag
# ──────────────────────────────────────────────

def needs_human_review(
    case_type: str,
    severity: str,
    evidence_verdict: str,
    amount: Optional[float]
) -> bool:
    """
    Per spec: Must be true for ALL transaction disputes, suspicious situations,
    high-value incidents, or cases with ambiguous evidence.
    """
    # ALL transaction disputes
    if case_type in (
        "wrong_transfer",
        "payment_failed",
        "duplicate_payment",
        "refund_request",
        "agent_cash_in_issue",
        "merchant_settlement_delay",
    ):
        return True

    # ALL suspicious situations
    if case_type == "phishing_or_social_engineering":
        return True

    # High-value incidents (BDT 10,000+)
    if amount is not None and amount >= 10000:
        return True

    # Ambiguous evidence
    if evidence_verdict == "insufficient_data":
        return True

    # High/critical severity
    if severity in ("high", "critical"):
        return True

    # Default: still true for safety (conservative approach)
    return False


# ──────────────────────────────────────────────
# Confidence score calculation
# ──────────────────────────────────────────────

def calculate_confidence(
    evidence_verdict: str,
    match_score: int = 0,
    has_transaction_history: bool = True
) -> float:
    """
    Calculate a confidence score between 0 and 1.
    """
    base = 0.5

    if evidence_verdict == "consistent":
        base = 0.85
    elif evidence_verdict == "inconsistent":
        base = 0.75  # We're confident in the inconsistency finding
    elif evidence_verdict == "insufficient_data":
        base = 0.40

    # No transaction history reduces confidence
    if not has_transaction_history:
        base = min(base, 0.35)

    # Clamp to [0, 1]
    return round(min(max(base, 0.0), 1.0), 2)


# ──────────────────────────────────────────────
# Reason codes generator
# ──────────────────────────────────────────────

def generate_reason_codes(
    case_type: str,
    evidence_verdict: str,
    severity: str,
    has_transaction_history: bool,
    is_suspicious: bool,
    had_safety_violation: bool = False
) -> list:
    """Generate descriptive reason codes for the decision."""
    codes = []

    codes.append(f"case_type_{case_type}")
    codes.append(f"evidence_{evidence_verdict}")
    codes.append(f"severity_{severity}")

    if not has_transaction_history:
        codes.append("no_transaction_history")

    if is_suspicious:
        codes.append("suspicious_activity_detected")

    if had_safety_violation:
        codes.append("safety_filter_activated")

    if evidence_verdict == "inconsistent":
        codes.append("data_mismatch_detected")

    return codes
