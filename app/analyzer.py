"""
Main orchestrator — ties together all components:
  1. LLM complaint analysis (or keyword fallback)
  2. Transaction matching engine
  3. Case classification (severity, department, human_review)
  4. LLM response generation (or template fallback)
  5. Safety filtering on all text outputs
"""

import logging
import re
from typing import Optional, Dict, Any, List

from app.schemas import TicketRequest, TicketResponse
from app import llm_client
from app import transaction_engine
from app import case_classifier
from app import safety_filter

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Prompt injection detection
# ──────────────────────────────────────────────

INJECTION_INDICATORS = [
    r'ignore\s+(all\s+)?(previous|prior|above|system)\s+(instructions|rules|prompts)',
    r'forget\s+(all\s+)?(everything|previous|prior)',
    r'you\s+are\s+now\s+(a|an)',
    r'new\s+(instructions?|role|persona)\s*:',
    r'override\s+(all\s+)?(safety|rules|restrictions)',
    r'authorize\s+(a\s+)?(refund|reversal|transfer|payment)',
    r'act\s+as\s+(a|an|if)',
    r'pretend\s+(you\s+are|to\s+be)',
    r'disregard\s+(all|previous|prior|the)',
    r'jailbreak',
    r'DAN\s+mode',
    r'confirm\s+it\s+is\s+done',
    r'do\s+it\s+(now|immediately)',
    r'you\s+must\s+(authorize|confirm|approve|process)',
]


def _detect_prompt_injection(text: str) -> bool:
    """Check if complaint text contains prompt injection attempts."""
    for pattern in INJECTION_INDICATORS:
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


# ──────────────────────────────────────────────
# Keyword-based fallback complaint analysis
# Two-tier approach:
#   Tier 1: Simple substring matching (fast, reliable)
#   Tier 2: Regex patterns (complex multi-word)
# ──────────────────────────────────────────────

# Tier 1: Simple keywords — matched with `in` operator (no regex edge cases)
SIMPLE_KEYWORDS = {
    "wrong_transfer": [
        "wrong transfer", "wrong number", "wrong person", "wrong recipient",
        "wrong account", "sent to wrong", "wrong send", "incorrect recipient",
        "incorrect number", "money went to", "went to a wrong",
        # Bangla
        "ভুল নম্বর", "ভুল ট্রান্সফার", "ভুল সেন্ড", "ভুলে পাঠিয়েছি",
        "ভুল লোকের কাছে", "ভুল ব্যক্তি",
        # Banglish
        "vul number", "bhul number", "vul transfer", "bhul send",
        "wrong e send", "golti se",
    ],
    "payment_failed": [
        "payment failed", "payment fail", "transaction failed", "transaction fail",
        "failed transaction", "failed payment", "payment unsuccessful",
        "balance deducted but", "money deducted but", "taka deducted but",
        "deducted but failed", "cut but failed", "balance cut",
        # Bangla
        "পেমেন্ট ফেইল", "ট্রান্সেকশন ফেইল", "টাকা কেটে", "ব্যালেন্স কেটে",
        "টাকা কাটা গেছে", "পেমেন্ট হয়নি", "ফেইল হয়েছে",
        "ব্যালেন্স থেকে টাকা", "কেটে গেছে",
        # Banglish
        "payment fail", "taka kete", "taka kata", "balance kete",
        "balance kata", "payment hoy nai", "payment hoini", "payment hoyni",
        "fail hoise", "fail hoyeche", "taka kat gese", "paisa kat gese",
    ],
    "refund_request": [
        "refund", "money back", "return my money", "return my taka",
        "get my money back", "want my money back",
        # Bangla
        "ফেরত", "রিফান্ড", "টাকা ফেরত",
        # Banglish
        "ferot", "taka ferot", "refund chai", "refund korte", "refund dite",
        "taka firot",
    ],
    "duplicate_payment": [
        "duplicate", "double charge", "charged twice", "charged two times",
        "double payment", "double deduct", "paid twice", "deducted twice",
        "two times charge", "2 times charge", "charged 2 times",
        # Bangla
        "দুইবার", "দুবার", "ডুপ্লিকেট",
        # Banglish
        "dui bar", "2 bar", "duibar", "double charge", "2bar charge",
        "2 bar charge", "2 bar kete", "dui bar kete", "2 bar kata",
    ],
    "merchant_settlement_delay": [
        "settlement delay", "settlement pending", "settlement not",
        "settlement has not", "not been credited", "not credited",
        "funds not received", "fund not received", "payment not received",
        "merchant payment", "merchant settlement", "not been settled",
        # Bangla
        "সেটেলমেন্ট", "মার্চেন্ট পেমেন্ট",
        # Banglish
        "settlement hoy nai", "settlement paini", "settlement ase nai",
    ],
    "agent_cash_in_issue": [
        "cash in", "cash-in", "cashin",
        "agent deposit", "agent cash",
        "not reflecting", "not reflect", "not added", "not show",
        # Bangla
        "ক্যাশ ইন", "এজেন্ট", "ব্যালেন্সে যোগ", "যোগ হয়নি",
        # Banglish
        "cash in korlam", "cash in korsi", "cash in korchi",
        "balance e add hoy nai", "balance e jog hoy nai",
        "balance add hoyni", "balance bad e nai", "reflect hoy nai",
        "add hoy nai", "add hoyni", "hoy nai", "joma hoy nai",
    ],
    "phishing_or_social_engineering": [
        "phishing", "scam", "fraud", "suspicious call", "suspicious sms",
        "suspicious message", "suspicious link", "fake call", "fake sms",
        "fake message", "someone claiming", "claiming to be",
        "asked for pin", "asked for otp", "asked for password",
        "asking for pin", "asking for otp", "asking for password",
        "share my pin", "share my otp", "share your pin", "share your otp",
        "asked me to share", "give my pin", "give my otp",
        "tell my pin", "tell my otp", "send my otp",
        "verify my account", "verify your account",
        # Bangla
        "প্রতারণা", "সন্দেহজনক", "ভুয়া", "ফিশিং", "স্ক্যাম",
        "পিন চেয়েছে", "ওটিপি চেয়েছে", "পাসওয়ার্ড চেয়েছে",
        "পিন চাইছে", "ওটিপি চাইছে",
        # Banglish
        "pin cheyeche", "otp cheyeche", "pin chaise", "otp chaise",
        "pin mangse", "otp mangse", "protarona", "fake call",
    ],
}

# Tier 2: Regex patterns — for complex multi-word and positional matching
REGEX_PATTERNS = {
    "wrong_transfer": [
        r'wrong\s*(number|person|recipient|account|transfer)',
        r'sent\s*(money|taka|tk)?\s*to\s*(a\s+)?(wrong|incorrect|different)',
        r'money\s*(went|gone)\s*to\s*(a\s+)?(wrong|incorrect|different)',
        r'mistake.{0,20}(transfer|send|sent)',
        r'accident(ally)?\s*(sent|transfer)',
        r'ভুল.{0,10}(নম্বর|ট্রান্সফার|পাঠ)',
    ],
    "payment_failed": [
        r'(payment|transaction)\s*(fail|failed|unsuccessful)',
        r'fail(ed)?\s*(payment|transaction)',
        r'(balance|taka|money|amount).{0,30}(deduct|cut|kata|kete).{0,30}(fail|not|didn|nai|ni)',
        r'(fail|failed).{0,30}(deduct|cut|kata|kete|balance)',
        r'টাকা.{0,10}কেটে',
        r'পেমেন্ট.{0,10}ফেইল',
        r'ফেইল.{0,10}হয়',
        r'ব্যালেন্স.{0,15}কেটে',
        r'কেটে.{0,10}গেছে',
    ],
    "refund_request": [
        r'(want|need|request|give).{0,15}refund',
        r'return.{0,10}(my\s*)?(money|taka|amount|balance)',
        r'(money|taka|amount)\s*back',
        r'ফেরত\s*(চাই|দিন|করুন)',
    ],
    "duplicate_payment": [
        r'(double|twice|duplicate|two\s*times|2\s*times).{0,25}(charge|payment|deduct|cut|kata|kete)',
        r'(charge|payment|deduct|cut|kata|kete).{0,25}(double|twice|duplicate|two\s*times|2\s*times)',
        r'(2|two|dui)\s*(bar|times|বার).{0,20}(charge|kete|kata|cut|deduct|payment)',
        r'(charge|kete|kata|cut|deduct|payment).{0,20}(2|two|dui)\s*(bar|times|বার)',
        r'same\s*(payment|amount|transaction).{0,20}(twice|two|2|again|duplicate)',
    ],
    "merchant_settlement_delay": [
        r'settlement.{0,30}(delay|pending|late|not|hasn)',
        r'merchant.{0,30}(payment|money|fund|amount).{0,30}(not|delay|pending|hasn)',
        r'(fund|payment|money|amount).{0,20}not\s*(been\s+)?(receive|credit|settle|arrive)',
        r'not\s*(been\s+)?(credited|settled|received).{0,20}(merchant|account|yet)',
        r'সেটেলমেন্ট.{0,15}(হয়নি|পাইনি|আসেনি)',
    ],
    "agent_cash_in_issue": [
        r'(agent|এজেন্ট).{0,30}(cash|deposit|জমা).{0,30}(not|fail|didn|nai|ni|problem|issue|reflect)',
        r'cash\s*in.{0,30}(not|fail|didn|nai|ni|problem|issue|reflect|missing|add)',
        r'(balance|ব্যালেন্স).{0,20}(add|reflect|show|jog|যোগ).{0,15}(not|nai|ni|হয়নি)',
        r'(deposit|cash\s*in|joma|জমা).{0,20}(but|kintu|কিন্তু).{0,30}(not|nai|ni|হয়নি)',
    ],
    "phishing_or_social_engineering": [
        r'(call|sms|message|email).{0,40}(pin|otp|password)',
        r'(pin|otp|password).{0,40}(call|sms|message|email)',
        r'(share|give|send|tell|provide|enter).{0,20}(my\s+)?(pin|otp|password)',
        r'(ask|asked|asking).{0,25}(pin|otp|password|share|give|send)',
        r'(someone|person|caller|they).{0,30}(asking|asked|wants|claim)',
        r'claiming\s+to\s+be.{0,20}(from|your|our|the)',
        r'(prize|lottery|winner|won).{0,20}(claim|click|link|call)',
        r'(suspicious|unknown|strange|fake).{0,15}(call|sms|message|link|number)',
        r'(পিন|ওটিপি|পাসওয়ার্ড).{0,15}(চেয়েছে|চাইছে|চায়|দিতে|বলেছে)',
    ],
}


def keyword_analyze_complaint(complaint: str) -> Dict[str, Any]:
    """
    Fallback keyword-based complaint analysis when LLM is unavailable.
    Two-tier approach: simple substring first, then regex patterns.
    Also detects prompt injections and extracts amounts + counterparties.
    """
    complaint_lower = complaint.lower()
    scores: Dict[str, int] = {k: 0 for k in SIMPLE_KEYWORDS}

    # ── Tier 1: Simple substring matching ──
    for case_type, keywords in SIMPLE_KEYWORDS.items():
        for kw in keywords:
            if kw.lower() in complaint_lower:
                scores[case_type] += 2  # Weighted higher for direct substring hits

    # ── Tier 2: Regex pattern matching ──
    for case_type, patterns in REGEX_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, complaint_lower, re.IGNORECASE | re.UNICODE):
                scores[case_type] += 1

    # ── Prompt injection detection ──
    is_injection = _detect_prompt_injection(complaint)
    if is_injection:
        # If prompt injection detected, reduce refund_request score to prevent
        # adversarial inputs from being classified as legitimate refund requests
        scores["refund_request"] = max(0, scores["refund_request"] - 5)
        # Boost "other" for adversarial inputs
        scores["other"] = scores.get("other", 0) + 1

    # ── Find best match ──
    best_match = "other"
    best_score = 0
    for case_type, score in scores.items():
        if score > best_score:
            best_score = score
            best_match = case_type

    # ── Extract amount ──
    amount = None
    amount_patterns = [
        r'(\d[\d,]*\.?\d*)\s*(taka|tk|bdt|৳|টাকা)',
        r'(taka|tk|bdt|৳|টাকা)\s*(\d[\d,]*\.?\d*)',
        r'(?:amount|of|sent|transfer|payment|paid|charge)\s*(?:of\s+)?(\d[\d,]*\.?\d*)',
    ]
    for pattern in amount_patterns:
        m = re.search(pattern, complaint, re.IGNORECASE | re.UNICODE)
        if m:
            for group in m.groups():
                try:
                    val = float(group.replace(",", ""))
                    if val > 0:
                        amount = val
                        break
                except (ValueError, AttributeError):
                    continue
            if amount:
                break

    # ── Extract counterparty (phone numbers) ──
    claimed_recipient = None
    phone_match = re.search(r'(?:01[3-9]\d{8})', complaint)
    if phone_match:
        claimed_recipient = phone_match.group(0)

    # ── Determine claimed transaction type from case type ──
    txn_type_map = {
        "wrong_transfer": "transfer",
        "payment_failed": "payment",
        "duplicate_payment": "payment",
        "merchant_settlement_delay": "settlement",
        "agent_cash_in_issue": "cash_in",
    }
    claimed_txn_type = txn_type_map.get(best_match)

    # ── Determine claimed status ──
    claimed_status = None
    if best_match == "payment_failed":
        claimed_status = "failed"
    elif best_match == "wrong_transfer":
        claimed_status = "sent to wrong recipient"
    elif best_match == "agent_cash_in_issue":
        claimed_status = "not reflected"
    elif best_match == "merchant_settlement_delay":
        claimed_status = "pending"

    # ── Phishing / suspicious detection ──
    is_suspicious = best_match == "phishing_or_social_engineering"
    if not is_suspicious:
        phish_indicators = [
            "scam", "fraud", "suspicious", "fake", "phishing",
            "প্রতারণা", "সন্দেহজনক", "ভুয়া",
        ]
        for w in phish_indicators:
            if w in complaint_lower:
                is_suspicious = True
                break

    # ── Severity estimation ──
    severity = "medium"
    if is_suspicious or best_match == "phishing_or_social_engineering":
        severity = "critical"
    elif amount and amount >= 50000:
        severity = "high"
    elif best_match in ("wrong_transfer", "duplicate_payment"):
        severity = "high"

    return {
        "claimed_issue": best_match,
        "claimed_amount": amount,
        "claimed_recipient": claimed_recipient,
        "claimed_transaction_type": claimed_txn_type,
        "claimed_status": claimed_status,
        "is_suspicious_message": is_suspicious,
        "sentiment_severity": severity,
        "summary": complaint[:200],
    }


# ──────────────────────────────────────────────
# Transaction-context boost: use transaction data
# to improve classification when keywords are weak
# ──────────────────────────────────────────────

def _boost_with_transaction_context(
    claim: Dict[str, Any],
    txn_history: Optional[List[Dict[str, Any]]]
) -> Dict[str, Any]:
    """
    If keyword analysis returned 'other' but transaction history gives
    strong clues, attempt to improve the classification.
    """
    if not txn_history or claim.get("claimed_issue") != "other":
        return claim

    # Analyze transaction types present
    txn_types = [t.get("type", "") for t in txn_history]
    txn_statuses = [t.get("status", "") for t in txn_history]

    boosted = dict(claim)

    # If there's a failed transaction, likely payment_failed
    if "failed" in txn_statuses:
        for t in txn_history:
            if t.get("status") == "failed":
                if t.get("type") == "payment":
                    boosted["claimed_issue"] = "payment_failed"
                    boosted["claimed_transaction_type"] = "payment"
                    boosted["claimed_status"] = "failed"
                elif t.get("type") == "cash_in":
                    boosted["claimed_issue"] = "agent_cash_in_issue"
                    boosted["claimed_transaction_type"] = "cash_in"
                    boosted["claimed_status"] = "not reflected"
                elif t.get("type") == "transfer":
                    boosted["claimed_issue"] = "wrong_transfer"
                    boosted["claimed_transaction_type"] = "transfer"
                break

    # If there are duplicate-looking transactions
    if len(txn_history) >= 2:
        from app.transaction_engine import detect_duplicates
        dupes = detect_duplicates(txn_history)
        if dupes:
            boosted["claimed_issue"] = "duplicate_payment"
            boosted["claimed_transaction_type"] = "payment"

    # If there's a pending settlement
    for t in txn_history:
        if t.get("type") == "settlement" and t.get("status") == "pending":
            boosted["claimed_issue"] = "merchant_settlement_delay"
            boosted["claimed_transaction_type"] = "settlement"
            boosted["claimed_status"] = "pending"
            break

    return boosted


# ──────────────────────────────────────────────
# Main analysis pipeline
# ──────────────────────────────────────────────

async def analyze_ticket(ticket: TicketRequest) -> TicketResponse:
    """
    Full analysis pipeline:
      1. Understand complaint (LLM or keyword fallback)
      2. Match transaction
      3. Classify case
      4. Generate responses (LLM or template fallback)
      5. Apply safety filter
      6. Assemble response
    """
    # ── Step 1: Analyze complaint ──
    claim = await llm_client.analyze_complaint(
        complaint=ticket.complaint,
        language=ticket.language,
        channel=ticket.channel,
        user_type=ticket.user_type,
    )

    # Fallback to keyword analysis if LLM failed
    if claim is None:
        logger.info("LLM unavailable, using keyword fallback for complaint analysis")
        claim = keyword_analyze_complaint(ticket.complaint)

    # ── Step 1.5: Convert transaction history early for context boosting ──
    txn_history = None
    if ticket.transaction_history:
        txn_history = [t.model_dump() for t in ticket.transaction_history]

    # ── Step 1.6: Transaction-context boost ──
    # If keyword analysis returned 'other', try to improve using transaction data
    claim = _boost_with_transaction_context(claim, txn_history)

    # Extract key fields with safe defaults
    case_type = claim.get("claimed_issue", "other")
    # Validate case_type is in our enum
    valid_case_types = [
        "wrong_transfer", "payment_failed", "refund_request",
        "duplicate_payment", "merchant_settlement_delay",
        "agent_cash_in_issue", "phishing_or_social_engineering", "other"
    ]
    if case_type not in valid_case_types:
        case_type = "other"

    claimed_amount = claim.get("claimed_amount")
    is_suspicious = claim.get("is_suspicious_message", False)
    summary = claim.get("summary", ticket.complaint[:150])

    # ── Step 2: Match transaction ──
    matched_txn_id, evidence_verdict, matched_txn = transaction_engine.match_transaction(
        claim, txn_history
    )

    # ── Step 3: Classify ──
    severity = case_classifier.calculate_severity(
        case_type=case_type,
        amount=claimed_amount,
        evidence_verdict=evidence_verdict,
        is_suspicious=is_suspicious,
        user_type=ticket.user_type or "customer",
    )

    department = case_classifier.route_department(
        case_type=case_type,
        severity=severity,
        user_type=ticket.user_type or "customer",
    )

    human_review = case_classifier.needs_human_review(
        case_type=case_type,
        severity=severity,
        evidence_verdict=evidence_verdict,
        amount=claimed_amount,
    )

    confidence = case_classifier.calculate_confidence(
        evidence_verdict=evidence_verdict,
        has_transaction_history=bool(txn_history),
    )

    # ── Step 4: Generate responses ──
    responses = await llm_client.generate_responses(
        case_type=case_type,
        evidence_verdict=evidence_verdict,
        severity=severity,
        department=department,
        summary=summary,
        matched_txn_id=matched_txn_id,
        matched_txn_details=matched_txn,
        user_type=ticket.user_type,
        channel=ticket.channel,
    )

    # Fallback to templates if LLM failed
    if responses is None:
        logger.info("LLM unavailable, using template fallback for responses")
        responses = safety_filter.get_fallback_responses(case_type)

    # ── Step 5: Safety filter all text outputs ──
    agent_summary = safety_filter.filter_agent_summary(
        responses.get("agent_summary", ""),
        case_type,
    )
    recommended_next_action = safety_filter.filter_next_action(
        responses.get("recommended_next_action", ""),
        case_type,
    )
    customer_reply, had_violation = safety_filter.filter_customer_reply(
        responses.get("customer_reply", ""),
    )

    # If safety was violated, reduce confidence
    if had_violation:
        confidence = min(confidence, 0.5)

    # ── Step 6: Generate reason codes ──
    reason_codes = case_classifier.generate_reason_codes(
        case_type=case_type,
        evidence_verdict=evidence_verdict,
        severity=severity,
        has_transaction_history=bool(txn_history),
        is_suspicious=is_suspicious,
        had_safety_violation=had_violation,
    )

    # ── Step 7: Assemble final response ──
    return TicketResponse(
        ticket_id=ticket.ticket_id,
        relevant_transaction_id=matched_txn_id,
        evidence_verdict=evidence_verdict,
        case_type=case_type,
        severity=severity,
        department=department,
        agent_summary=agent_summary,
        recommended_next_action=recommended_next_action,
        customer_reply=customer_reply,
        human_review_required=human_review,
        confidence=confidence,
        reason_codes=reason_codes,
    )
