"""POST /api/agent/tailor: the resume tailoring agent, wrapped around Smart Analysis code.

Safety:
- Off by default. Only user ids listed in the AGENT_USERS env var (comma separated)
  can use it. With AGENT_USERS empty, every request gets 404.
- It never reads or changes credits, payments, or the database. The only database
  call is the same login check the other endpoints use.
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


def _allowed_users():
    return {user.strip() for user in os.getenv("AGENT_USERS", "").split(",") if user.strip()}


@agent_bp.route("/tailor", methods=["POST", "OPTIONS"])
def tailor():
    if request.method == "OPTIONS":
        return ("", 204)

    allowed = _allowed_users()
    if not allowed:
        return jsonify({"error": "not_found"}), 404

    supabase = _make_supabase()
    if not supabase:
        return jsonify({"error": "server_misconfigured"}), 500
    uid = _resolve_uid(supabase)
    if not uid:
        return jsonify({"error": "Unauthorized"}), 401
    if uid not in allowed:
        return jsonify({"error": "forbidden"}), 403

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
