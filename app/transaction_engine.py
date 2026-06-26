"""
Transaction matching engine — the core evidence evaluator.
Pure deterministic Python. No LLM involved. This is where we win the 35-point
evidence reasoning block.

Strategy:
  1. Score each transaction against the complaint's claims
  2. Pick the best match
  3. Determine evidence verdict by comparing claim vs actual transaction data
  4. Detect duplicate payments across the history
"""

from typing import Optional, Tuple, List, Dict, Any
import re


# ──────────────────────────────────────────────
# Transaction type mapping for case types
# ──────────────────────────────────────────────

CASE_TYPE_TO_TXN_TYPES = {
    "wrong_transfer": ["transfer"],
    "payment_failed": ["payment"],
    "refund_request": ["transfer", "payment", "cash_out", "refund"],
    "duplicate_payment": ["payment"],
    "merchant_settlement_delay": ["settlement"],
    "agent_cash_in_issue": ["cash_in"],
    "phishing_or_social_engineering": [],  # may not have specific txn type
    "other": [],
}


def normalize_counterparty(value: str) -> str:
    """Normalize phone numbers and IDs for fuzzy matching."""
    # Strip common prefixes and non-digit characters for phone numbers
    digits = re.sub(r'\D', '', value)
    # Handle Bangladeshi numbers: +880, 880, 0 prefix
    if digits.startswith("880") and len(digits) >= 13:
        digits = digits[3:]
    if digits.startswith("0") and len(digits) >= 11:
        digits = digits[1:]
    return digits if digits else value.lower().strip()


def match_counterparty(claimed: str, actual: str) -> bool:
    """Check if the claimed recipient matches the transaction counterparty."""
    if not claimed or not actual:
        return False

    # Direct substring match
    claimed_lower = claimed.lower().strip()
    actual_lower = actual.lower().strip()
    if claimed_lower in actual_lower or actual_lower in claimed_lower:
        return True

    # Normalize and compare digits (for phone numbers)
    claimed_norm = normalize_counterparty(claimed)
    actual_norm = normalize_counterparty(actual)
    if claimed_norm and actual_norm:
        if claimed_norm in actual_norm or actual_norm in claimed_norm:
            return True

    return False


def score_transaction(
    claim: Dict[str, Any],
    txn: Dict[str, Any],
    index: int,
    total: int
) -> int:
    """
    Score how well a transaction matches the customer's claims.
    Higher score = better match.
    """
    score = 0

    # --- Amount matching (strong signal) ---
    claimed_amount = claim.get("claimed_amount")
    if claimed_amount is not None and claimed_amount > 0:
        txn_amount = txn.get("amount", 0)
        if abs(txn_amount - claimed_amount) < 0.01:
            score += 5  # Exact match
        elif abs(txn_amount - claimed_amount) < 10:
            score += 2  # Close match (rounding, fees)

    # --- Transaction type matching ---
    claimed_issue = claim.get("claimed_issue", "other")
    expected_types = CASE_TYPE_TO_TXN_TYPES.get(claimed_issue, [])
    if expected_types and txn.get("type") in expected_types:
        score += 3

    # --- Counterparty matching ---
    claimed_recipient = claim.get("claimed_recipient")
    if claimed_recipient:
        if match_counterparty(claimed_recipient, txn.get("counterparty", "")):
            score += 4  # Counterparty match is very strong

    # --- Transaction type from claim ---
    claimed_txn_type = claim.get("claimed_transaction_type")
    if claimed_txn_type and txn.get("type") == claimed_txn_type:
        score += 2

    # --- Status relevance ---
    claimed_status = claim.get("claimed_status", "")
    txn_status = txn.get("status", "")
    if claimed_status:
        status_lower = claimed_status.lower()
        if "fail" in status_lower and txn_status == "failed":
            score += 2
        elif "pend" in status_lower and txn_status == "pending":
            score += 2
        elif ("deduct" in status_lower or "cut" in status_lower) and txn_status in ("completed", "failed"):
            score += 1

    # --- Recency bias (more recent transactions are more likely to be the subject) ---
    # Give slight bonus to the first transactions (assumed most recent)
    recency_bonus = max(0, (total - index))
    score += min(recency_bonus, 2)

    return score


def detect_duplicates(transactions: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """
    Detect potential duplicate payments — same amount + same counterparty
    within the transaction list.
    Returns pairs of transaction IDs that look like duplicates.
    """
    if not transactions or len(transactions) < 2:
        return []

    duplicates = []
    for i in range(len(transactions)):
        for j in range(i + 1, len(transactions)):
            txn_a = transactions[i]
            txn_b = transactions[j]

            # Same amount
            if abs(txn_a.get("amount", 0) - txn_b.get("amount", 0)) > 0.01:
                continue

            # Same counterparty
            if not match_counterparty(
                txn_a.get("counterparty", ""), txn_b.get("counterparty", "")
            ):
                continue

            # Both completed or one pending
            statuses = {txn_a.get("status"), txn_b.get("status")}
            if "completed" in statuses:
                duplicates.append((
                    txn_a.get("transaction_id", ""),
                    txn_b.get("transaction_id", "")
                ))

    return duplicates


def determine_evidence_verdict(
    claim: Dict[str, Any],
    txn: Dict[str, Any],
    all_transactions: List[Dict[str, Any]]
) -> str:
    """
    Compare the customer's claim against the actual transaction data.

    Returns:
        "consistent"        — transaction data SUPPORTS the claim
        "inconsistent"      — transaction data CONTRADICTS the claim
        "insufficient_data" — cannot determine from available data
    """
    issue = claim.get("claimed_issue", "other")
    txn_status = txn.get("status", "")
    txn_type = txn.get("type", "")

    # ── WRONG TRANSFER ──
    if issue == "wrong_transfer":
        if txn_type == "transfer" and txn_status == "completed":
            return "consistent"  # A transfer did go through
        if txn_type == "transfer" and txn_status == "failed":
            return "inconsistent"  # Transfer never went through
        if txn_type == "transfer" and txn_status == "reversed":
            return "inconsistent"  # Already reversed
        if txn_type == "transfer" and txn_status == "pending":
            return "consistent"  # Transfer in progress, concern is valid

    # ── PAYMENT FAILED ──
    if issue == "payment_failed":
        if txn_status == "failed":
            return "consistent"  # Payment indeed failed
        if txn_status == "completed":
            return "inconsistent"  # Payment actually went through fine
        if txn_status == "pending":
            return "consistent"  # Still processing, valid concern
        if txn_status == "reversed":
            return "consistent"  # Something went wrong enough to reverse

    # ── DUPLICATE PAYMENT ──
    if issue == "duplicate_payment":
        dupes = detect_duplicates(all_transactions)
        if dupes:
            return "consistent"  # Duplicates found in history
        else:
            return "inconsistent"  # No duplicates visible in the data

    # ── REFUND REQUEST ──
    if issue == "refund_request":
        if txn_status == "completed":
            return "consistent"  # Original transaction exists, refund request is valid
        if txn_status == "reversed":
            return "inconsistent"  # Already refunded/reversed
        if txn_status == "failed":
            return "inconsistent"  # Transaction failed, no money to refund
        if txn_status == "pending":
            return "consistent"  # Transaction exists

    # ── MERCHANT SETTLEMENT DELAY ──
    if issue == "merchant_settlement_delay":
        if txn_type == "settlement" and txn_status == "pending":
            return "consistent"  # Settlement is indeed pending
        if txn_type == "settlement" and txn_status == "completed":
            return "inconsistent"  # Settlement already completed
        if txn_type == "settlement" and txn_status == "failed":
            return "consistent"  # Settlement failed, merchant has valid concern
        # If txn is a payment (not settlement), it's partial data
        if txn_type == "payment" and txn_status == "completed":
            return "insufficient_data"  # Payment went through but no settlement data

    # ── AGENT CASH-IN ISSUE ──
    if issue == "agent_cash_in_issue":
        if txn_type == "cash_in" and txn_status == "failed":
            return "consistent"  # Cash-in did fail
        if txn_type == "cash_in" and txn_status == "completed":
            return "inconsistent"  # Cash-in actually worked
        if txn_type == "cash_in" and txn_status == "pending":
            return "consistent"  # Still processing, concern is valid
        if txn_type == "cash_in" and txn_status == "reversed":
            return "consistent"  # Something went wrong

    # ── PHISHING / SOCIAL ENGINEERING ──
    if issue == "phishing_or_social_engineering":
        # Phishing reports are about external threats, not transaction mismatch
        # If there's suspicious activity in transactions, that supports the claim
        if txn_status in ("completed", "pending"):
            # Check if there might be unauthorized transactions
            return "insufficient_data"  # Can't determine if txn was authorized from data alone
        return "insufficient_data"

    # ── DEFAULT: Don't guess ──
    return "insufficient_data"


def match_transaction(
    claim: Dict[str, Any],
    transaction_history: Optional[List[Dict[str, Any]]]
) -> Tuple[Optional[str], str, Optional[Dict[str, Any]]]:
    """
    Main entry point: match a complaint against transaction history.

    Returns:
        (matched_transaction_id, evidence_verdict, matched_transaction_dict)
    """
    # No transaction history at all
    if not transaction_history or len(transaction_history) == 0:
        return None, "insufficient_data", None

    # Convert Transaction objects to dicts if needed
    txn_dicts = []
    for t in transaction_history:
        if isinstance(t, dict):
            txn_dicts.append(t)
        else:
            txn_dicts.append(t.model_dump() if hasattr(t, 'model_dump') else dict(t))

    # Score each transaction
    scored = []
    for i, txn in enumerate(txn_dicts):
        s = score_transaction(claim, txn, i, len(txn_dicts))
        scored.append((txn, s))

    # Sort by score descending
    scored.sort(key=lambda x: x[1], reverse=True)

    best_txn, best_score = scored[0]

    # If the best score is 0, no meaningful match was found
    if best_score <= 0:
        return None, "insufficient_data", None

    # Determine the evidence verdict for the best matching transaction
    verdict = determine_evidence_verdict(claim, best_txn, txn_dicts)

    return best_txn.get("transaction_id"), verdict, best_txn
