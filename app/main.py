"""
QueueStorm Investigator — FastAPI application.
Two endpoints: GET /health and POST /analyze-ticket.
"""

import os
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from dotenv import load_dotenv

from app.schemas import TicketRequest
from app.analyzer import analyze_ticket

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "info").upper(),
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("queuestorm")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events."""
    logger.info("🚀 QueueStorm Investigator starting up...")
    logger.info(f"   Gemini API key configured: {'Yes' if os.getenv('GEMINI_API_KEY') else 'No (using fallbacks)'}")
    yield
    logger.info("🛑 QueueStorm Investigator shutting down...")


app = FastAPI(
    title="QueueStorm Investigator",
    description="Internal copilot for support agents — analyzes tickets, matches evidence, and drafts safe responses.",
    version="1.0.0",
    lifespan=lifespan,
)


# ──────────────────────────────────────────────
# GET /health
# ──────────────────────────────────────────────

@app.get("/health")
async def health():
    """Proves the backend is running and ready."""
    return {"status": "ok"}


# ──────────────────────────────────────────────
# POST /analyze-ticket
# ──────────────────────────────────────────────

@app.post("/analyze-ticket")
async def analyze_ticket_endpoint(request: Request):
    """
    Accepts a customer support ticket and returns structured evaluation.
    Handles all error cases with proper HTTP status codes.
    """
    # ── Parse JSON body ──
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid JSON payload. Please send a valid JSON body."},
        )

    # ── Validate required fields ──
    if not isinstance(body, dict):
        return JSONResponse(
            status_code=400,
            content={"error": "Request body must be a JSON object."},
        )

    if "ticket_id" not in body:
        return JSONResponse(
            status_code=400,
            content={"error": "Missing required field: ticket_id"},
        )

    if "complaint" not in body:
        return JSONResponse(
            status_code=400,
            content={"error": "Missing required field: complaint"},
        )

    # ── Check for empty complaint ──
    if not body.get("complaint", "").strip():
        return JSONResponse(
            status_code=422,
            content={"error": "Complaint text cannot be empty."},
        )

    # ── Validate with Pydantic ──
    try:
        ticket = TicketRequest(**body)
    except ValidationError as e:
        # Extract user-friendly error messages
        errors = []
        for err in e.errors():
            field = " → ".join(str(loc) for loc in err.get("loc", []))
            msg = err.get("msg", "Invalid value")
            errors.append(f"{field}: {msg}")

        return JSONResponse(
            status_code=422,
            content={"error": "Validation error", "details": errors},
        )

    # ── Run analysis pipeline ──
    try:
        result = await analyze_ticket(ticket)
        return JSONResponse(
            status_code=200,
            content=result.model_dump(),
        )
    except Exception as e:
        logger.error(f"Internal error processing ticket {body.get('ticket_id', 'unknown')}: {e}", exc_info=True)
        return JSONResponse(
            status_code=500,
            content={"error": "Internal server error. Please try again later."},
        )


# ──────────────────────────────────────────────
# Run directly with: python -m app.main
# ──────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "0.0.0.0")
    uvicorn.run("app.main:app", host=host, port=port, reload=True)
