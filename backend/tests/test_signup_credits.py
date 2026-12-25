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
        self.assertLessEqual(set(saved_row), ProfilesTable.COLUMNS)  # no email column

    def test_existing_user_gets_no_extra_credits(self):
        response = self.signup(existing_profiles=[{"user_id": "new-user"}])
        self.assertEqual(response.status_code, 409)
        self.supabase.table.return_value.upsert.assert_not_called()


class ProfilesTable:
    """A tiny stand-in for the profiles table that remembers inserted rows.

    Like the real table, it rejects columns that do not exist (it has no email column).
    """

    COLUMNS = {"user_id", "credits", "avatar_url", "subscription_id",
               "subscription_status", "subscription_period_end"}

    def __init__(self, rows, insert_fails=False):
        self.rows = list(rows)
        self.inserts = []
        self.insert_fails = insert_fails

    def table(self, name):
        store = self

        class Query:
            def select(self, columns):
                self.result = list(store.rows)
                return self

            def eq(self, column, value):
                self.result = [r for r in self.result if r.get(column) == value]
                return self

            def limit(self, count):
                self.result = self.result[:count]
                return self

            def insert(self, row):
                self.new_row = row
                self.result = None
                return self

            def execute(self):
                if self.result is None:  # an insert
                    unknown = set(self.new_row) - ProfilesTable.COLUMNS
                    if unknown:
                        raise RuntimeError(f"column profiles.{sorted(unknown)[0]} does not exist")
                    if store.insert_fails:
                        raise RuntimeError("duplicate key value violates unique constraint")
                    store.inserts.append(self.new_row)
                    store.rows.append(self.new_row)
                    return SimpleNamespace(data=[self.new_row])
                return SimpleNamespace(data=self.result)

        return Query()


class FirstLoginTests(unittest.TestCase):
    """The real signup path: after email confirmation the website calls /api/me."""

    def me(self, table):
        user = SimpleNamespace(id="new-user", email="a@b.com", user_metadata={})
        table.auth = SimpleNamespace(get_user=lambda token: SimpleNamespace(user=user))
        with patch.object(authorization, "_get_supabase", return_value=table):
            return create_app().test_client().get("/api/me", headers={"Authorization": "Bearer token"})

    def test_first_login_creates_profile_with_5_credits(self):
        table = ProfilesTable(rows=[])
        response = self.me(table)
        self.assertEqual(response.get_json()["credits"], 5)
        self.assertEqual([r["credits"] for r in table.inserts], [5])

    def test_second_login_does_not_give_more_credits(self):
        table = ProfilesTable(rows=[])
        self.me(table)
        response = self.me(table)
        self.assertEqual(response.get_json()["credits"], 5)
        self.assertEqual(len(table.inserts), 1)

    def test_existing_profile_is_never_changed(self):
        table = ProfilesTable(rows=[{"user_id": "new-user", "credits": 2}])
        self.assertEqual(self.me(table).get_json()["credits"], 2)
        self.assertEqual(table.inserts, [])

    def test_failed_insert_does_not_break_login(self):
        table = ProfilesTable(rows=[], insert_fails=True)
        response = self.me(table)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["credits"], 0)


if __name__ == "__main__":
    unittest.main()
