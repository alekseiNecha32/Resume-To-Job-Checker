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


class FakeQuery:
    """A read query on a fake table that applies eq, gt and limit like Supabase does."""

    def __init__(self, rows):
        self.rows = list(rows)

    def eq(self, column, value):
        self.rows = [r for r in self.rows if r.get(column) == value]
        return self

    def gt(self, column, value):
        self.rows = [r for r in self.rows if (r.get(column) or 0) > value]
        return self

    def limit(self, count):
        self.rows = self.rows[:count]
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


class FakeSupabase:
    """Fake database. Reads work; any write is recorded so tests can prove none happen."""

    def __init__(self, user_id, profiles=(), purchases=()):
        self.auth = MagicMock()
        self.auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(id=user_id))
        self.data = {"profiles": list(profiles), "purchases": list(purchases)}
        self.writes = []

    def table(self, name):
        supabase = self

        class Table:
            def select(self, *columns):
                return FakeQuery(supabase.data.get(name, []))

            def __getattr__(self, method):  # insert, update, upsert, delete
                return lambda *args, **kwargs: supabase.writes.append((name, method))

        return Table()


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
        self.login(ME, purchases=[{"id": 1, "user_id": ME, "amount_cents": 500}])
        p = patch.object(agent_api, "ml_score", fake_score)
        p.start()
        self.addCleanup(p.stop)

    def login(self, user_id, profiles=(), purchases=()):
        self.supabase = FakeSupabase(user_id, profiles, purchases)
        p = patch.object(agent_api, "_make_supabase", return_value=self.supabase)
        p.start()
        self.addCleanup(p.stop)

    def post(self, body=None, token="Bearer good-token", enabled="true"):
        headers = {"Authorization": token} if token else {}
        with patch.dict(os.environ, {"AGENT_ENABLED": enabled}):
            return self.client.post(
                "/api/agent/tailor",
                json=body if body is not None else {"resume_text": RESUME, "job_text": JOB},
                headers=headers,
            )

    def test_off_by_default(self):
        self.assertEqual(self.post(enabled="").status_code, 404)
        self.assertEqual(self.post(enabled="false").status_code, 404)

    def test_needs_login(self):
        self.assertEqual(self.post(token=None).status_code, 401)

    def test_user_who_never_paid_is_refused(self):
        self.login(SOMEONE_ELSE)
        self.assertEqual(self.post().status_code, 402)

    def test_promo_code_credits_do_not_count(self):
        self.login(SOMEONE_ELSE, purchases=[{"id": 2, "user_id": SOMEONE_ELSE, "amount_cents": 0}])
        self.assertEqual(self.post().status_code, 402)

    def test_another_users_purchase_does_not_count(self):
        self.login(SOMEONE_ELSE, purchases=[{"id": 1, "user_id": ME, "amount_cents": 500}])
        self.assertEqual(self.post().status_code, 402)

    def test_paid_subscription_is_allowed(self):
        for status in ("active", "cancelling"):
            with self.subTest(status=status):
                self.login(SOMEONE_ELSE, profiles=[{"user_id": SOMEONE_ELSE, "subscription_status": status}])
                self.model.replies = [reply(text="Done")]
                self.assertEqual(self.post().status_code, 200)

    def test_ended_subscription_is_refused(self):
        self.login(SOMEONE_ELSE, profiles=[{"user_id": SOMEONE_ELSE, "subscription_status": "cancelled"}])
        self.assertEqual(self.post().status_code, 402)

    def test_agent_does_not_run_if_payment_check_fails(self):
        self.supabase.table = MagicMock(side_effect=RuntimeError("database down"))
        self.assertEqual(self.post().status_code, 503)
        self.assertEqual(self.model.offered_tools, set())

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

    def status(self, token="Bearer good-token", enabled="true"):
        headers = {"Authorization": token} if token else {}
        with patch.dict(os.environ, {"AGENT_ENABLED": enabled}):
            return self.client.get("/api/agent/status", headers=headers)

    def test_status_when_switched_off(self):
        self.assertEqual(self.status(enabled="").get_json(), {"enabled": False, "allowed": False})

    def test_status_for_a_paying_user(self):
        self.assertEqual(self.status().get_json(), {"enabled": True, "allowed": True})

    def test_status_for_a_user_who_never_paid_or_is_logged_out(self):
        self.assertFalse(self.status(token=None).get_json()["allowed"])
        self.login(SOMEONE_ELSE)
        self.assertFalse(self.status().get_json()["allowed"])

    def test_status_never_fails(self):
        self.supabase.table = MagicMock(side_effect=RuntimeError("database down"))
        response = self.status()
        self.assertEqual((response.status_code, response.get_json()["allowed"]), (200, False))

    def test_never_changes_credits_or_anything_in_the_database(self):
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.supabase.writes, [])


if __name__ == "__main__":
    unittest.main()
