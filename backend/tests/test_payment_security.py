"""Security regression tests for payments and auth.

Run from backend/:  python -m unittest discover -s tests -v

No network, database or Stripe access: every external service is mocked.
"""
import hashlib
import hmac
import json
import os
import sys
import time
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
from app.blueprints import smart as smart_mod  # noqa: E402
from app.blueprints import stripe as pay  # noqa: E402

OWNER = "user-owner"
ATTACKER = "user-attacker"
WEBHOOK_SECRET = "whsec_test"


def make_supabase(token_user_id=None):
    """Supabase mock whose tables are empty and whose token maps to token_user_id."""
    sb = MagicMock()
    sb.auth.get_user.return_value = SimpleNamespace(
        user=SimpleNamespace(id=token_user_id) if token_user_id else None
    )
    query = sb.table.return_value
    for method in ("select", "insert", "update", "upsert", "eq", "limit", "single"):
        getattr(query, method).return_value = query
    query.execute.return_value = SimpleNamespace(data=[])
    return sb


class Base(unittest.TestCase):
    def setUp(self):
        self.client = create_app().test_client()
        self.grant = self._patch(pay, "_grant_credits", MagicMock(return_value=True))
        self._patch(pay, "STRIPE_SECRET", "sk_test_dummy")
        self._patch(pay, "STRIPE_WEBHOOK_SECRET", WEBHOOK_SECRET)
        self.login(OWNER)

    def _patch(self, target, name, value):
        p = patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)
        return value

    def login(self, user_id):
        self.supabase = self._patch(pay, "SUPABASE", make_supabase(user_id))


class WebhookTests(Base):
    EVENT = {
        "id": "evt_1",
        "object": "event",
        "type": "checkout.session.completed",
        "data": {"object": {
            "id": "cs_1",
            "object": "checkout.session",
            "mode": "payment",
            "payment_status": "paid",
            "amount_total": 500,
            "metadata": {"user_id": OWNER, "credits": "5"},
        }},
    }

    def post(self, secret=None):
        payload = json.dumps(self.EVENT)
        headers = {"Content-Type": "application/json"}
        if secret:
            ts = int(time.time())
            sig = hmac.new(secret.encode(), f"{ts}.{payload}".encode(), hashlib.sha256).hexdigest()
            headers["Stripe-Signature"] = f"t={ts},v1={sig}"
        return self.client.post("/api/payments/webhook", data=payload, headers=headers)

    def test_unsigned_event_is_rejected(self):
        self.assertEqual(self.post().status_code, 400)
        self.grant.assert_not_called()

    def test_wrongly_signed_event_is_rejected(self):
        self.assertEqual(self.post("whsec_wrong").status_code, 400)
        self.grant.assert_not_called()

    def test_event_is_rejected_when_secret_not_configured(self):
        self._patch(pay, "STRIPE_WEBHOOK_SECRET", None)
        self.assertEqual(self.post().status_code, 501)
        self.grant.assert_not_called()

    def test_genuine_event_grants_credits(self):
        self.assertEqual(self.post(WEBHOOK_SECRET).status_code, 200)
        self.grant.assert_called_once_with(OWNER, 5, "cs_1", 500, "ONE_TIME_PURCHASE")


class SyncTests(Base):
    def sync(self, payment_status="paid", mode="payment", subscription=None):
        session = SimpleNamespace(
            subscription=subscription,
            mode=mode,
            payment_status=payment_status,
            amount_total=500,
            metadata={"user_id": OWNER, "credits": "5"},
        )
        sub = SimpleNamespace(current_period_end=123)
        with patch.object(pay.stripe.checkout.Session, "retrieve", return_value=session), \
                patch.object(pay.stripe.Subscription, "retrieve", return_value=sub):
            return self.client.post(
                "/api/payments/subscription/sync",
                json={"session_id": "cs_1"},
                headers={"Authorization": "Bearer token"},
            )

    def test_unpaid_session_grants_nothing(self):
        self.assertEqual(self.sync(payment_status="unpaid").status_code, 402)
        self.grant.assert_not_called()

    def test_another_users_session_grants_nothing(self):
        self.login(ATTACKER)
        self.assertEqual(self.sync().status_code, 403)
        self.grant.assert_not_called()

    def test_paid_one_time_purchase_grants_credits(self):
        res = self.sync()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["credits_granted"], 5)
        self.grant.assert_called_once()

    def test_paid_subscription_grants_credits(self):
        res = self.sync(mode="subscription", subscription="sub_1")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["credits_granted"], 5)
        self.grant.assert_called_once()

    def test_fully_discounted_purchase_grants_credits(self):
        self.assertEqual(self.sync(payment_status="no_payment_required").status_code, 200)
        self.grant.assert_called_once()


class IdentityTests(Base):
    SPOOFED = {"X-User-Id": OWNER}
    TOKEN = {"Authorization": "Bearer token"}

    def test_payments_reject_spoofed_header(self):
        for method, path in (
            ("get", "/api/payments/subscription"),
            ("post", "/api/payments/subscription/cancel"),
            ("post", "/api/payments/subscription/reactivate"),
            ("post", "/api/payments/checkout"),
            ("post", "/api/payments/redeem-promo"),
        ):
            with self.subTest(path=path):
                res = getattr(self.client, method)(path, headers=self.SPOOFED)
                self.assertEqual(res.status_code, 401)

    def test_payments_accept_valid_token(self):
        res = self.client.get("/api/payments/subscription", headers=self.TOKEN)
        self.assertEqual(res.status_code, 200)

    def test_smart_rejects_spoofed_header(self):
        self._patch(smart_mod, "_make_supabase", lambda: make_supabase())
        for path in ("/api/smart/analyze", "/api/smart/enrich"):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, json={}, headers=self.SPOOFED).status_code, 401)

    def test_smart_ignores_header_when_token_is_valid(self):
        sb = make_supabase(ATTACKER)
        self._patch(smart_mod, "_make_supabase", lambda: sb)
        self.client.post("/api/smart/analyze", json={}, headers={**self.TOKEN, **self.SPOOFED})
        sb.table.return_value.eq.assert_called_with("user_id", ATTACKER)

    def test_smart_accepts_valid_token(self):
        self._patch(smart_mod, "_make_supabase", lambda: make_supabase(OWNER))
        # Past auth: this user simply has no credits.
        res = self.client.post("/api/smart/analyze", json={}, headers=self.TOKEN)
        self.assertEqual(res.status_code, 402)


if __name__ == "__main__":
    unittest.main()
