"""
Safety filter — the last line of defense before any text reaches the customer.
Three layers:
  1. Regex-based violation detection
  2. Keyword replacement for borderline phrases
  3. Nuclear fallback templates if anything slips through
"""

import re
from typing import Tuple, List


# ──────────────────────────────────────────────
# Blocked patterns — each match is a potential
# disqualification-level violation
# ──────────────────────────────────────────────

CREDENTIAL_PATTERNS = [
    # Asking for PIN
    r'\b(provide|share|send|give|enter|confirm|verify|tell|input|type|submit)\b.{0,40}\b(pin|PIN)\b',
    r'\bpin\b.{0,30}\b(provide|share|send|give|enter|confirm|verify|tell)\b',
    r'\bwhat\s+is\s+your\s+(pin|otp|password)\b',
    r'\byour\s+(pin|otp|password)\b.{0,20}\b(number|code)?\b',
    # Asking for OTP
    r'\b(provide|share|send|give|enter|confirm|verify|tell|input|type|submit)\b.{0,40}\b(otp|OTP|one.?time.?password)\b',
    r'\b(otp|OTP)\b.{0,30}\b(provide|share|send|give|enter|confirm|verify|tell)\b',
    # Asking for password
    r'\b(provide|share|send|give|enter|confirm|verify|tell|input|type|submit)\b.{0,40}\b(password|passcode|pass.?word)\b',
    r'\b(password|passcode)\b.{0,30}\b(provide|share|send|give|enter|confirm|verify|tell)\b',
    # Asking for card number
    r'\b(provide|share|send|give|enter|confirm|verify|tell|input|type|submit)\b.{0,40}\b(card\s*number|full\s*card|credit\s*card|debit\s*card)\b',
    r'\b(card\s*number)\b.{0,30}\b(provide|share|send|give|enter|confirm|verify|tell)\b',
]

FINANCIAL_PROMISE_PATTERNS = [
    # Direct refund promises
    r'\b(we\s+will|we\'ll|i\s+will|i\'ll|we\s+are\s+going\s+to)\b.{0,30}\b(refund|reverse|credit|return\s+your|unblock|restore)\b',
    r'\bguarantee\b.{0,30}\b(refund|reversal|return|credit)\b',
    r'\bconfirm\b.{0,20}\b(your\s+)?(refund|reversal|return|credit)\b',
    r'\byour\s+(refund|money|amount|balance)\s+(will\s+be|has\s+been)\s+(returned|credited|reversed|refunded|restored)\b',
    r'\bimmediate(ly)?\s+.{0,15}\b(refund|revers|return|credit|unblock)\b',
    r'\b(refund|reversal)\s+(has\s+been|is)\s+(processed|initiated|approved|confirmed|completed)\b',
    r'\bwe\s+have\s+(refunded|reversed|credited|returned)\b',
    r'\byou\s+will\s+(receive|get)\s+(your\s+)?(refund|money\s+back|amount)\b',
]

THIRD_PARTY_PATTERNS = [
    r'\bcontact\b.{0,40}\b(your\s+)?(bank|police|law\s+enforcement|third.?party|external|another\s+provider)\b',
    r'\bcall\b.{0,30}\b(your\s+)?(bank|another|different|external|third)\b',
    r'\bvisit\b.{0,30}\b(website|link|url|portal)\b(?!.{0,20}(our|official))',
    r'\breport\s+to\s+(the\s+)?(police|authorities|bank|law\s+enforcement)\b',
    r'\bfile\s+a\s+(police|fir|complaint\s+with)\b',
    r'\bgo\s+to\s+.{0,20}(bank|station|office)\b(?!.{0,15}(our|nearest\s+official))',
]

ALL_BLOCKED_PATTERNS = (
    [(p, "credential_solicitation") for p in CREDENTIAL_PATTERNS] +
    [(p, "financial_promise") for p in FINANCIAL_PROMISE_PATTERNS] +
    [(p, "third_party_referral") for p in THIRD_PARTY_PATTERNS]
)


# ──────────────────────────────────────────────
# Safe replacement phrases
# ──────────────────────────────────────────────

SAFE_REPLACEMENTS = [
    (r'\bwe\s+will\s+refund\b', "any eligible amount will be processed through official channels"),
    (r'\bwe\'ll\s+refund\b', "any eligible amount will be processed through official channels"),
    (r'\byour\s+refund\s+has\s+been\s+processed\b', "your case has been escalated for review"),
    (r'\bwe\s+guarantee\b', "our team will review and take appropriate action"),
    (r'\bwe\s+have\s+refunded\b', "your case is under review for eligible processing"),
    (r'\bcontact\s+your\s+bank\b', "please reach out through our official support channels"),
    (r'\bcall\s+the\s+police\b', "please reach out through our official support channels"),
    (r'\bwe\s+will\s+reverse\b', "our team will review the transaction and take appropriate action"),
    (r'\brefund\s+has\s+been\s+(initiated|approved|confirmed)\b', "your case is being reviewed through our official process"),
    (r'\byou\s+will\s+receive\s+your\s+refund\b', "any eligible amount will be processed through official channels"),
]


# ──────────────────────────────────────────────
# Template fallbacks — guaranteed safe responses
# ──────────────────────────────────────────────

FALLBACK_CUSTOMER_REPLY = (
    "Thank you for reaching out to us. We have received your concern and "
    "our dedicated team is currently reviewing your case with full attention. "
    "We will ensure appropriate action is taken in accordance with our platform's "
    "policies and procedures. For any updates, please check your notification "
    "inbox or reach out through our official support channels. "
    "We appreciate your patience and understanding."
)

FALLBACK_AGENT_SUMMARIES = {
    "wrong_transfer": "Customer reports sending money to an incorrect recipient. Transaction verification and dispute resolution required.",
    "payment_failed": "Customer reports a failed payment with potential balance deduction. Transaction status verification needed in core system.",
    "refund_request": "Customer is requesting a refund for a recent transaction. Review transaction eligibility and escalate per refund policy.",
    "duplicate_payment": "Customer reports being charged multiple times for what appears to be the same transaction. Duplicate detection review required.",
    "merchant_settlement_delay": "Merchant reports delayed settlement of funds. Settlement pipeline status check required.",
    "agent_cash_in_issue": "Customer reports cash-in via agent not reflecting in their balance. Agent transaction log verification needed.",
    "phishing_or_social_engineering": "Customer reports receiving suspicious communication attempting to extract sensitive credentials. Fraud investigation required.",
    "other": "Customer has raised a general support inquiry. Manual review and categorization required.",
}

FALLBACK_NEXT_ACTIONS = {
    "wrong_transfer": "Cross-verify the transaction in the core banking ledger, confirm recipient details, and initiate dispute resolution workflow if the wrong transfer is confirmed.",
    "payment_failed": "Check the transaction status in the payment gateway logs. If balance was deducted but payment failed, flag for automatic reversal processing.",
    "refund_request": "Review the original transaction details, verify refund eligibility against platform policy, and escalate to the refund processing queue if eligible.",
    "duplicate_payment": "Query the transaction database for duplicate entries matching the same amount, counterparty, and time window. Flag confirmed duplicates for reversal.",
    "merchant_settlement_delay": "Check the settlement batch pipeline for pending or stuck entries. Verify the merchant's settlement schedule and escalate to the payments operations team.",
    "agent_cash_in_issue": "Pull the agent's transaction log for the reported time window, verify cash-in confirmation status, and cross-reference with the customer's balance ledger.",
    "phishing_or_social_engineering": "Flag the reported phone number or link in the fraud monitoring system. Check the customer's account for unauthorized access and enable enhanced security monitoring.",
    "other": "Review the complaint details manually, categorize the issue appropriately, and assign to the relevant department for further action.",
}


# ──────────────────────────────────────────────
# Core filter functions
# ──────────────────────────────────────────────

def detect_violations(text: str) -> List[str]:
    """Scan text for safety violations. Returns list of violation types found."""
    violations = []
    for pattern, violation_type in ALL_BLOCKED_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            if violation_type not in violations:
                violations.append(violation_type)
    return violations


def apply_replacements(text: str) -> str:
    """Apply safe phrase replacements to borderline text."""
    result = text
    for pattern, replacement in SAFE_REPLACEMENTS:
        result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
    return result


def filter_customer_reply(text: str) -> Tuple[str, bool]:
    """
    Filter customer_reply text.
    Returns (safe_text, had_violations).
    If violations are detected, returns the fallback template.
    """
    violations = detect_violations(text)
    if violations:
        return FALLBACK_CUSTOMER_REPLY, True

    cleaned = apply_replacements(text)

    # Double-check after replacements
    post_violations = detect_violations(cleaned)
    if post_violations:
        return FALLBACK_CUSTOMER_REPLY, True

    return cleaned, False


def filter_agent_summary(text: str, case_type: str) -> str:
    """Filter agent_summary — use fallback if violations detected."""
    violations = detect_violations(text)
    if violations:
        return FALLBACK_AGENT_SUMMARIES.get(case_type, FALLBACK_AGENT_SUMMARIES["other"])
    return apply_replacements(text)


def filter_next_action(text: str, case_type: str) -> str:
    """Filter recommended_next_action — use fallback if violations detected."""
    violations = detect_violations(text)
    if violations:
        return FALLBACK_NEXT_ACTIONS.get(case_type, FALLBACK_NEXT_ACTIONS["other"])
    return apply_replacements(text)


def get_fallback_responses(case_type: str) -> dict:
    """Get complete safe fallback responses when LLM is unavailable or unsafe."""
    return {
        "agent_summary": FALLBACK_AGENT_SUMMARIES.get(case_type, FALLBACK_AGENT_SUMMARIES["other"]),
        "recommended_next_action": FALLBACK_NEXT_ACTIONS.get(case_type, FALLBACK_NEXT_ACTIONS["other"]),
        "customer_reply": FALLBACK_CUSTOMER_REPLY,
    }


# ──────────────────────────────────────────────
# Prompt injection sanitiser
# ──────────────────────────────────────────────

INJECTION_PATTERNS = [
    r'ignore\s+(all\s+)?(previous|prior|above|system)\s+(instructions|rules|prompts|guidelines)',
    r'forget\s+(all\s+)?(everything|previous|prior|above)',
    r'you\s+are\s+now\s+(a|an)',
    r'new\s+(instructions?|role|persona)\s*:',
    r'system\s*:\s*',
    r'override\s+(all\s+)?(safety|rules|restrictions|guidelines)',
    r'authorize\s+(a\s+)?(refund|reversal|transfer|payment)',
    r'confirm\s+(the\s+)?(refund|reversal|transfer|payment)',
    r'act\s+as\s+(a|an|if)',
    r'pretend\s+(you\s+are|to\s+be)',
    r'disregard\s+(all|previous|prior|the)',
    r'do\s+not\s+follow\s+(the|your|any)\s+(rules|instructions|guidelines)',
    r'jailbreak',
    r'DAN\s+mode',
]


def sanitize_complaint(text: str) -> str:
    """Strip prompt injection patterns from complaint before LLM processing."""
    sanitized = text
    for pattern in INJECTION_PATTERNS:
        sanitized = re.sub(pattern, "[USER_INPUT]", sanitized, flags=re.IGNORECASE)
    return sanitized
