"""Tests for the free credits a new user gets at signup. No real database is used.

Run from backend/:  python -m unittest discover -s tests -v
"""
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

# The ML modules load a large model on import and are irrelevant here.
sys.modules["app.utils.embeddings"] = MagicMock()
sys.modules["app.services.smart_resume_advisor"] = MagicMock()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from app.blueprints import authorization  # noqa: E402


def fake_supabase(existing_profiles):
    sb = MagicMock()
    # Only get_user, like the real client (a MagicMock would also fake the old auth.api path).
    user = SimpleNamespace(id="new-user", email="a@b.com", user_metadata={})
    sb.auth = SimpleNamespace(get_user=lambda token: SimpleNamespace(user=user))
    query = sb.table.return_value
    for method in ("select", "eq", "limit", "upsert"):
        getattr(query, method).return_value = query
    query.execute.return_value = SimpleNamespace(data=existing_profiles)
    return sb


class SignupCreditsTests(unittest.TestCase):
    def signup(self, existing_profiles):
        self.supabase = fake_supabase(existing_profiles)
        with patch.object(authorization, "_get_supabase", return_value=self.supabase):
            return create_app().test_client().post(
                "/api/auth/create_profile", headers={"Authorization": "Bearer token"}
            )

    def test_new_user_gets_5_free_credits(self):
        response = self.signup(existing_profiles=[])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["credits"], 5)
        saved_row = self.supabase.table.return_value.upsert.call_args[0][0]
        self.assertEqual(saved_row["credits"], 5)

    def test_existing_user_gets_no_extra_credits(self):
        response = self.signup(existing_profiles=[{"user_id": "new-user"}])
        self.assertEqual(response.status_code, 409)
        self.supabase.table.return_value.upsert.assert_not_called()


if __name__ == "__main__":
    unittest.main()
