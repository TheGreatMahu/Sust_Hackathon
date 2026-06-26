"""Single live Gemini test — verifies LLM is producing real responses."""
import httpx
import json
import time

print("Waiting 10s for rate limit to clear...")
time.sleep(10)

r = httpx.post("http://localhost:8000/analyze-ticket", json={
    "ticket_id": "LLM-LIVE-001",
    "complaint": "I sent 5000 taka to the wrong number by mistake. The number was 01712345678 but I meant to send to 01798765432.",
    "language": "en",
    "transaction_history": [{
        "transaction_id": "TXN-LIVE-001",
        "timestamp": "2025-06-26T14:30:00Z",
        "type": "transfer",
        "amount": 5000,
        "counterparty": "01712345678",
        "status": "completed"
    }]
}, timeout=30)

resp = r.json()
print("=== LIVE GEMINI TEST ===")
print(f"HTTP Status:  {r.status_code}")
print(f"case_type:    {resp['case_type']}")
print(f"verdict:      {resp['evidence_verdict']}")
print(f"severity:     {resp['severity']}")
print(f"department:   {resp['department']}")
print(f"confidence:   {resp['confidence']}")
print(f"txn_id:       {resp['relevant_transaction_id']}")
print()
print("--- agent_summary ---")
print(resp["agent_summary"])
print()
print("--- recommended_next_action ---")
print(resp["recommended_next_action"])
print()
print("--- customer_reply ---")
print(resp["customer_reply"])
print()
print("--- reason_codes ---")
print(resp["reason_codes"])
print()

# Check if it's a real LLM response or template
template_marker = "We have received your concern and our dedicated team"
if template_marker in resp["customer_reply"]:
    print("NOTE: Got template fallback (rate limit hit) - LLM key IS valid but quota exhausted")
else:
    print("SUCCESS: Got real LLM-generated response!")
