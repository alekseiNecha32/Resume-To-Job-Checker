"""Tests for POST /api/agent/tailor. Everything external is faked: no OpenAI, no
Supabase, no ML model.

Run from backend/:  python -m unittest discover -s tests -v
"""
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

# Set before importing the app, so load_dotenv() cannot pull in real credentials.
os.environ.update({
    "SUPABASE_URL": "",
    "SUPABASE_SERVICE_ROLE_KEY": "",
    "OPENAI_API_KEY": "",
    "STRIPE_SECRET_KEY": "sk_test_dummy",
    "STRIPE_WEBHOOK_SECRET": "whsec_test",
})

# The ML modules load a large model on import and are faked here.
sys.modules["app.utils.embeddings"] = MagicMock()
sys.modules["app.services.smart_resume_advisor"] = MagicMock()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from app.blueprints import agent_api  # noqa: E402

ME = "user-me"
SOMEONE_ELSE = "user-other"
RESUME = "Sam Example\n\nBuilt Python APIs\nCut costs by 40%"
JOB = "Needs Python and Kubernetes"


def call(tool, **arguments):
    return SimpleNamespace(type="function_call", name=tool, arguments=json.dumps(arguments), call_id="c1")


def reply(*tool_calls, text=""):
    return SimpleNamespace(
        output=list(tool_calls) or [SimpleNamespace(type="message")],
        output_text=text,
        usage=SimpleNamespace(total_tokens=10),
    )


class FakeOpenAI:
    """Plays back replies in order and records which tools it was offered."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.offered_tools = set()
        self.responses = SimpleNamespace(create=self.create)

    def with_options(self, **options):
        return self

    def create(self, **request):
        self.offered_tools = {tool["name"] for tool in request["tools"]}
        return self.replies.pop(0)


def fake_score(resume, job, job_title=""):
    return {"score": 70 if "Designed" in resume else 50, "top_gaps": ["kubernetes"]}


class TailorEndpointTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()
        self.model = FakeOpenAI(
            reply(call("check_match_score")),
            reply(call("save_suggestion", line_number=2, new_text="Designed Python APIs", reason="r")),
            reply(call("check_match_score")),
            reply(text="Done. Gaps: Kubernetes"),
        )
        self.app.config["OPENAI_CLIENT"] = self.model
        self.login(ME)
        p = patch.object(agent_api, "ml_score", fake_score)
        p.start()
        self.addCleanup(p.stop)

    def login(self, user_id):
        self.supabase = MagicMock()
        self.supabase.auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(id=user_id))
        p = patch.object(agent_api, "_make_supabase", return_value=self.supabase)
        p.start()
        self.addCleanup(p.stop)

    def post(self, body=None, token="Bearer good-token", users=ME):
        headers = {"Authorization": token} if token else {}
        with patch.dict(os.environ, {"AGENT_USERS": users}):
            return self.client.post(
                "/api/agent/tailor",
                json=body if body is not None else {"resume_text": RESUME, "job_text": JOB},
                headers=headers,
            )

    def test_off_by_default(self):
        self.assertEqual(self.post(users="").status_code, 404)

    def test_needs_login(self):
        self.assertEqual(self.post(token=None).status_code, 401)

    def test_only_listed_users(self):
        self.login(SOMEONE_ELSE)
        self.assertEqual(self.post().status_code, 403)

    def test_needs_resume_and_job(self):
        self.assertEqual(self.post(body={"resume_text": RESUME}).status_code, 400)

    def test_runs_the_agent_with_the_ml_score(self):
        response = self.post()
        data = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data["status"], "done")
        self.assertEqual((data["score_before"], data["score_after"]), (50, 70))
        self.assertEqual(data["suggestions"][0]["new"], "Designed Python APIs")
        self.assertIn("check_match_score", self.model.offered_tools)

    def test_never_touches_credits_or_the_database(self):
        self.post()
        self.supabase.table.assert_not_called()


if __name__ == "__main__":
    unittest.main()
