"""POST /api/agent/tailor: the resume tailoring agent, wrapped around Smart Analysis code.

Safety:
- One on/off switch for everyone: it is off unless AGENT_ENABLED is "true". When off,
  every request gets 404.
- Only paying users: an active subscription, or at least one paid credit purchase.
  Promo code credits do not count.
- The payment check only reads what the payment code already saves. It never changes
  credits, subscriptions, purchases, or anything else in the database. If the check
  fails, the agent does not run.
- Limits: MAX_STEPS model calls, a timeout on each one, and a cap on input size.
"""
import logging
import os

from flask import Blueprint, current_app, jsonify, request

from agent.harness import run_agent
from agent.scoring import ml_score
from agent.trace import MemoryTrace
from app.blueprints.smart import _make_supabase, _resolve_uid

agent_bp = Blueprint("agent", __name__, url_prefix="/api/agent")
logger = logging.getLogger(__name__)

MAX_CHARS = 20_000
MODEL_TIMEOUT_SECONDS = 30


# Subscription states the payment code saves while a subscription is paid for.
PAID_SUBSCRIPTION_STATES = ("active", "cancelling")


def _rows(response):
    data = getattr(response, "data", None) or []
    return data if isinstance(data, list) else [data]


def _is_paying_user(supabase, uid):
    """True if the user has a paid subscription or has ever paid for credits.

    Read only: these rows are written by the payment code in stripe.py.
    """
    profile = _rows(
        supabase.table("profiles").select("subscription_status").eq("user_id", uid).limit(1).execute()
    )
    if profile and profile[0].get("subscription_status") in PAID_SUBSCRIPTION_STATES:
        return True

    # Promo code credits are saved with amount_cents 0, so they do not count.
    paid = _rows(
        supabase.table("purchases").select("id").eq("user_id", uid).gt("amount_cents", 0).limit(1).execute()
    )
    return bool(paid)


def _agent_enabled():
    return os.getenv("AGENT_ENABLED", "").strip().lower() == "true"


@agent_bp.get("/status")
def status():
    """Tells the website whether to show the agent button. Read only, and never fails:
    on any problem it answers "not allowed", so the website just hides the button."""
    if not _agent_enabled():
        return jsonify({"enabled": False, "allowed": False}), 200
    try:
        supabase = _make_supabase()
        uid = _resolve_uid(supabase) if supabase else None
        allowed = bool(uid) and _is_paying_user(supabase, uid)
    except Exception:
        logger.exception("agent status check failed")
        allowed = False
    return jsonify({"enabled": True, "allowed": allowed}), 200


@agent_bp.route("/tailor", methods=["POST", "OPTIONS"])
def tailor():
    if request.method == "OPTIONS":
        return ("", 204)

    if not _agent_enabled():
        return jsonify({"error": "not_found"}), 404

    supabase = _make_supabase()
    if not supabase:
        return jsonify({"error": "server_misconfigured"}), 500
    uid = _resolve_uid(supabase)
    if not uid:
        return jsonify({"error": "Unauthorized"}), 401

    try:
        paying = _is_paying_user(supabase, uid)
    except Exception:
        # If payment status cannot be read, do not run the agent.
        logger.exception("agent payment check failed")
        return jsonify({"error": "payment_check_failed"}), 503
    if not paying:
        return jsonify({
            "error": "payment_required",
            "message": "The AI agent is available with a subscription or purchased credits.",
        }), 402

    client = current_app.config.get("OPENAI_CLIENT")
    if not client:
        return jsonify({"error": "openai_not_configured"}), 503

    body = request.get_json(silent=True) or {}
    resume = str(body.get("resume_text") or "")[:MAX_CHARS]
    job = str(body.get("job_text") or "")[:MAX_CHARS]
    job_title = str(body.get("job_title") or "")[:200]
    if not resume.strip() or not job.strip():
        return jsonify({"error": "Missing resume_text or job_text"}), 400

    def score(resume_text, job_text):
        return ml_score(resume_text, job_text, job_title)

    trace = MemoryTrace()
    try:
        result = run_agent(
            client.with_options(timeout=MODEL_TIMEOUT_SECONDS), resume, job, trace, score_fn=score
        )
    except Exception:
        logger.exception("agent run failed")
        return jsonify({"error": "internal_server_error"}), 500

    tools_used = [e["tool"] for e in trace.events if e["event"] == "tool_call"]
    # No resume text in the logs, only numbers and tool names.
    logger.info(
        "agent run status=%s steps=%s tokens=%s rejected=%s score=%s->%s tools=%s",
        result.status, result.steps, result.tokens, result.rejected,
        result.score_before, result.score_after, tools_used,
    )

    return jsonify({
        "status": result.status,
        "summary": result.answer,
        "suggestions": result.suggestions,
        "score_before": result.score_before,
        "score_after": result.score_after,
        "steps": result.steps,
        "tokens": result.tokens,
        "rejected_by_guardrail": result.rejected,
        "tools_used": tools_used,
    }), 200
