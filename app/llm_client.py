"""
Gemini LLM client — thin wrapper around the Google GenAI SDK.
Handles JSON parsing, retries, and graceful fallback when the API is down.
"""

import json
import os
import logging
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

# Global client instance
_client = None
_model_name = "gemini-2.0-flash"


def _get_client():
    """Lazy-initialise the Gemini client."""
    global _client
    if _client is not None:
        return _client

    try:
        from google import genai

        api_key = os.getenv("GEMINI_API_KEY", "")
        if not api_key:
            logger.warning("GEMINI_API_KEY not set — LLM features will use fallbacks")
            return None

        _client = genai.Client(api_key=api_key)
        logger.info(f"Gemini client initialised with model: {_model_name}")
        return _client

    except Exception as e:
        logger.error(f"Failed to initialise Gemini client: {e}")
        return None


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    """Extract JSON from LLM response, handling markdown code fences."""
    cleaned = text.strip()

    # Strip markdown code fences if present
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        # Remove first and last lines (fences)
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Try to find JSON object in the text
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                return json.loads(cleaned[start:end + 1])
            except json.JSONDecodeError:
                pass

    return None


async def analyze_complaint(
    complaint: str,
    language: Optional[str] = None,
    channel: Optional[str] = None,
    user_type: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Use Gemini to extract structured facts from a complaint.
    Returns parsed JSON dict or None if LLM is unavailable.
    """
    from app.prompts import COMPLAINT_ANALYSIS_SYSTEM, COMPLAINT_ANALYSIS_USER
    from app.safety_filter import sanitize_complaint

    client = _get_client()
    if client is None:
        return None

    # Sanitise complaint text before sending to LLM
    safe_complaint = sanitize_complaint(complaint)

    user_prompt = COMPLAINT_ANALYSIS_USER.format(
        complaint=safe_complaint,
        language=language or "unknown",
        channel=channel or "unknown",
        user_type=user_type or "customer",
    )

    try:
        response = client.models.generate_content(
            model=_model_name,
            contents=[
                {"role": "user", "parts": [{"text": COMPLAINT_ANALYSIS_SYSTEM + "\n\n" + user_prompt}]}
            ],
            config={
                "temperature": 0.1,  # Low temperature for consistent extraction
                "max_output_tokens": 1024,
            }
        )

        if response and response.text:
            result = _extract_json(response.text)
            if result:
                return result
            else:
                logger.warning(f"Failed to parse LLM complaint analysis: {response.text[:200]}")
                return None
        return None

    except Exception as e:
        logger.error(f"Gemini complaint analysis failed: {e}")
        return None


async def generate_responses(
    case_type: str,
    evidence_verdict: str,
    severity: str,
    department: str,
    summary: str,
    matched_txn_id: Optional[str],
    matched_txn_details: Optional[Dict],
    user_type: Optional[str] = None,
    channel: Optional[str] = None,
) -> Optional[Dict[str, str]]:
    """
    Use Gemini to generate agent_summary, recommended_next_action,
    and customer_reply.
    Returns parsed JSON dict or None if LLM is unavailable.
    """
    from app.prompts import RESPONSE_GENERATION_SYSTEM, RESPONSE_GENERATION_USER

    client = _get_client()
    if client is None:
        return None

    # Format matched transaction details
    txn_details_str = "No matching transaction found"
    if matched_txn_details:
        txn_details_str = json.dumps(matched_txn_details, indent=2)

    user_prompt = RESPONSE_GENERATION_USER.format(
        case_type=case_type,
        evidence_verdict=evidence_verdict,
        severity=severity,
        department=department,
        summary=summary,
        matched_txn_id=matched_txn_id or "None",
        matched_txn_details=txn_details_str,
        user_type=user_type or "customer",
        channel=channel or "unknown",
    )

    try:
        response = client.models.generate_content(
            model=_model_name,
            contents=[
                {"role": "user", "parts": [{"text": RESPONSE_GENERATION_SYSTEM + "\n\n" + user_prompt}]}
            ],
            config={
                "temperature": 0.3,  # Slightly more creative for natural responses
                "max_output_tokens": 1500,
            }
        )

        if response and response.text:
            result = _extract_json(response.text)
            if result:
                return result
            else:
                logger.warning(f"Failed to parse LLM response generation: {response.text[:200]}")
                return None
        return None

    except Exception as e:
        logger.error(f"Gemini response generation failed: {e}")
        return None
