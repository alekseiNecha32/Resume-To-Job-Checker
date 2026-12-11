import os
import stripe
from flask import Blueprint, request, jsonify, current_app
from supabase import create_client
from dotenv import load_dotenv
load_dotenv()

stripe_bp = Blueprint("stripe_payments", __name__, url_prefix="/api/payments")

STRIPE_SECRET = os.getenv("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

if STRIPE_SECRET:
    stripe.api_key = STRIPE_SECRET

SUPABASE = None
if SUPABASE_URL and SUPABASE_KEY:
    try:
        SUPABASE = create_client(SUPABASE_URL, SUPABASE_KEY)
    except Exception:
        pass

PACKS = {
    "pro": {"credits": 10, "amount_dollars": 5, "interval": "month"},
}

CUSTOM_USD_PER_CREDIT = 1  # $1 per credit for one-time purchases


def _resolve_user_id(req):
    auth = req.headers.get("Authorization", "") or ""
    if auth.lower().startswith("bearer "):
        token = auth.split(" ", 1)[1].strip()
        try:
            if SUPABASE:
                resp = None
                if hasattr(SUPABASE.auth, "get_user"):
                    resp = SUPABASE.auth.get_user(token)
                elif hasattr(SUPABASE.auth, "api") and hasattr(SUPABASE.auth.api, "get_user"):
                    resp = SUPABASE.auth.api.get_user(token)

                if resp:
                    user = None
                    if hasattr(resp, "user") and resp.user:
                        user = resp.user
                    elif isinstance(resp, dict):
                        user = resp.get("user") or (resp.get("data") or {}).get("user")

                    if user:
                        uid = user.get("id") if isinstance(user, dict) else getattr(user, "id", None)
                        if uid:
                            return uid
        except Exception as e:
            current_app.logger.warning("supabase get_user failed: %s", type(e).__name__)

    # Never fall back to a client-supplied header: only a verified token proves identity.
    return None


@stripe_bp.post("/checkout")
def checkout():
    """
    Create a Stripe Checkout Session.
    Body: { packId?, credits? }.
    Server enforces pricing:
      - packId == "pro" -> $5/month subscription for 10 credits/month
      - packId == "custom" -> $1 per credit one-time payment
    Returns: { url: "<stripe_checkout_url>" }
    """
    if not STRIPE_SECRET:
        return jsonify({"error": "stripe_not_configured", "message": "Set STRIPE_SECRET_KEY on server"}), 501

    body = request.get_json(silent=True) or {}
    pack_id = body.get("packId", "pro")
    user_id = _resolve_user_id(request) or ""

    if not user_id:
        return jsonify({"error": "unauthorized", "message": "Could not resolve user identity"}), 401

    origin = (request.headers.get("Origin") or FRONTEND_URL or "").rstrip("/")
    if not origin:
        origin = "http://localhost:5173"

    try:
        if pack_id == "pro":
            pack = PACKS[pack_id]
            credits = pack["credits"]
            amount_cents = int(round(pack["amount_dollars"] * 100))
            interval = pack.get("interval", "month")
            product_name = f"Pro Subscription — {credits} credits/{interval}"

            session = stripe.checkout.Session.create(
                payment_method_types=["card"],
                mode="subscription",
                line_items=[
                    {
                        "price_data": {
                            "currency": "usd",
                            "product_data": {"name": product_name},
                            "unit_amount": amount_cents,
                            "recurring": {"interval": interval},
                        },
                        "quantity": 1,
                    }
                ],
                subscription_data={
                    "metadata": {"user_id": user_id, "pack_id": pack_id, "credits": str(credits)},
                },
                metadata={"user_id": user_id, "pack_id": pack_id, "credits": str(credits)},
                success_url=f"{origin}/pay/success?session_id={{CHECKOUT_SESSION_ID}}",
                cancel_url=f"{origin}/pay/cancel",
            )
        else:
            try:
                credits = int(body.get("credits") or 0)
            except Exception:
                return jsonify({"error": "invalid_credits"}), 400
            if credits < 1:
                return jsonify({"error": "invalid_credits", "message": "Minimum 1 credit"}), 400

            amount_cents = credits * CUSTOM_USD_PER_CREDIT * 100
            product_name = f"Credit Pack — {credits} credits"

            session = stripe.checkout.Session.create(
                payment_method_types=["card"],
                mode="payment",
                line_items=[
                    {
                        "price_data": {
                            "currency": "usd",
                            "product_data": {"name": product_name},
                            "unit_amount": amount_cents,
                        },
                        "quantity": 1,
                    }
                ],
                metadata={"user_id": user_id, "pack_id": "custom", "credits": str(credits)},
                success_url=f"{origin}/pay/success?session_id={{CHECKOUT_SESSION_ID}}",
                cancel_url=f"{origin}/pay/cancel",
            )

        return jsonify({"url": session.url}), 200
    except stripe.error.StripeError:
        current_app.logger.exception("Stripe error during checkout")
        return jsonify({"error": "stripe_error"}), 502
    except Exception:
        current_app.logger.exception("checkout error")
        return jsonify({"error": "internal_server_error"}), 500


def _grant_credits(uid, credits, stripe_id, amount_cents, status="COMPLETED"):
    """Helper to grant credits and record purchase. Returns True on success."""
    if not SUPABASE or not uid:
        current_app.logger.warning("Cannot grant credits: supabase or uid missing")
        return False

    try:
        try:
            profile_check = SUPABASE.table("profiles").select("user_id").eq("user_id", uid).execute()
            profile_data = getattr(profile_check, "data", None) or (profile_check.get("data") if isinstance(profile_check, dict) else None)
            if not profile_data:
                SUPABASE.table("profiles").insert({"user_id": uid, "credits": 0}).execute()
        except Exception as profile_err:
            if "duplicate" not in str(profile_err).lower() and "23505" not in str(profile_err):
                current_app.logger.warning("Profile check/create failed: %s", type(profile_err).__name__)

        try:
            SUPABASE.table("purchases").insert({
                "user_id": uid,
                "amount_cents": amount_cents,
                "credits_granted": credits,
                "status": status,
                "stripe_session_id": stripe_id,
            }).execute()
        except Exception as insert_err:
            if "duplicate" in str(insert_err).lower() or "unique" in str(insert_err).lower() or "23505" in str(insert_err):
                return True
            raise

        current_credits = 0
        try:
            cur = SUPABASE.table("profiles").select("credits").eq("user_id", uid).limit(1).execute()
            cur_data = getattr(cur, "data", None) or (cur.get("data") if isinstance(cur, dict) else None)
            if cur_data and isinstance(cur_data, list) and len(cur_data) > 0:
                current_credits = int(cur_data[0].get("credits") or 0)
            elif cur_data and isinstance(cur_data, dict):
                current_credits = int(cur_data.get("credits") or 0)
        except Exception as read_err:
            current_app.logger.warning("Could not read current credits: %s", type(read_err).__name__)

        new_credits = current_credits + credits
        SUPABASE.table("profiles").update({"credits": new_credits}).eq("user_id", uid).execute()
        return True
    except Exception:
        current_app.logger.exception("Failed to grant credits")
        return False


def _update_subscription_status(uid, subscription_id, status, period_end=None):
    """Update user's subscription info in profiles table."""
    if not SUPABASE or not uid:
        current_app.logger.warning("Cannot update subscription: supabase or uid missing")
        return
    try:
        update_data = {
            "subscription_id": subscription_id,
            "subscription_status": status,
        }
        if period_end:
            update_data["subscription_period_end"] = period_end

        SUPABASE.table("profiles").update(update_data).eq("user_id", uid).execute()
    except Exception:
        current_app.logger.exception("Failed to update subscription status")


@stripe_bp.post("/webhook")
def webhook():
    """
    Handle Stripe webhooks for subscriptions.
    Events handled:
      - checkout.session.completed: Initial subscription, grant first month credits
      - invoice.paid: Recurring payment, grant monthly credits
      - customer.subscription.deleted: Subscription cancelled
    """
    payload = request.data
    sig_header = request.headers.get("Stripe-Signature")
    event = None

    # Unsigned events must never be processed: anyone could forge a payment.
    if not STRIPE_WEBHOOK_SECRET:
        current_app.logger.error("STRIPE_WEBHOOK_SECRET is not set; rejecting webhook")
        return jsonify({"error": "webhook_not_configured"}), 501
    if not sig_header:
        current_app.logger.warning("Webhook rejected: missing Stripe-Signature header")
        return jsonify({"error": "invalid_webhook"}), 400

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, STRIPE_WEBHOOK_SECRET)
    except Exception:
        current_app.logger.exception("Webhook signature verification failed")
        return jsonify({"error": "invalid_webhook"}), 400

    event_type = event.get("type")
    current_app.logger.info("Webhook received: %s", event_type)

    if event_type == "checkout.session.completed":
        session = event["data"]["object"]
        stripe_session_id = session.get("id")
        subscription_id = session.get("subscription")
        mode = session.get("mode")

        metadata = session.get("metadata", {}) or {}
        uid = metadata.get("user_id")

        if subscription_id and uid:
            period_end = None
            try:
                sub = stripe.Subscription.retrieve(subscription_id)
                period_end = getattr(sub, "current_period_end", None) or getattr(sub, "cancel_at", None)
            except Exception:
                current_app.logger.warning("Could not retrieve subscription for period_end")
            _update_subscription_status(uid, subscription_id, "active", period_end)

        elif mode == "payment" and uid:
            try:
                credits = int(metadata.get("credits", "0") or 0)
            except Exception:
                credits = 0
            amount_total = int(session.get("amount_total") or 0)

            if credits > 0:
                already_processed = False
                if SUPABASE:
                    try:
                        res = SUPABASE.table("purchases").select("id").eq("stripe_session_id", stripe_session_id).limit(1).execute()
                        already = getattr(res, "data", None) or (res.get("data") if isinstance(res, dict) else None)
                        if already:
                            already_processed = True
                    except Exception:
                        current_app.logger.exception("Failed idempotency check")

                if not already_processed:
                    _grant_credits(uid, credits, stripe_session_id, amount_total, "ONE_TIME_PURCHASE")

    elif event_type == "invoice.paid":
        invoice = event["data"]["object"]
        invoice_id = invoice.get("id")
        subscription_id = invoice.get("subscription")
        amount_paid = int(invoice.get("amount_paid") or 0)
        billing_reason = invoice.get("billing_reason")

        if billing_reason == "subscription_create":
            return jsonify({"received": True}), 200

        if SUPABASE:
            try:
                res = SUPABASE.table("purchases").select("id").eq("stripe_session_id", invoice_id).limit(1).execute()
                already = getattr(res, "data", None) or (res.get("data") if isinstance(res, dict) else None)
                if already:
                    return jsonify({"received": True}), 200
            except Exception:
                current_app.logger.exception("Failed idempotency check")

        uid = None
        credits = PACKS.get("pro", {}).get("credits", 10)
        period_end = None

        if subscription_id:
            try:
                sub = stripe.Subscription.retrieve(subscription_id)
                sub_metadata = getattr(sub, "metadata", {}) or {}
                uid = sub_metadata.get("user_id") if isinstance(sub_metadata, dict) else getattr(sub_metadata, "user_id", None)
                period_end = getattr(sub, "current_period_end", None) or getattr(sub, "cancel_at", None)
                credits_str = sub_metadata.get("credits") if isinstance(sub_metadata, dict) else getattr(sub_metadata, "credits", None)
                if credits_str:
                    credits = int(credits_str)
            except Exception:
                current_app.logger.exception("Failed to retrieve subscription")

        if uid and credits > 0:
            _grant_credits(uid, credits, invoice_id, amount_paid, "SUBSCRIPTION_RENEWAL")
            if subscription_id:
                _update_subscription_status(uid, subscription_id, "active", period_end)
        else:
            current_app.logger.warning("Cannot grant credits: uid or credits missing")

    elif event_type == "customer.subscription.deleted":
        subscription = event["data"]["object"]
        subscription_id = subscription.get("id")
        metadata = subscription.get("metadata", {}) or {}
        uid = metadata.get("user_id")

        if uid:
            _update_subscription_status(uid, subscription_id, "cancelled")

    return jsonify({"received": True}), 200


@stripe_bp.get("/subscription")
def get_subscription():
    """Get current user's subscription status. Also fetches period_end from Stripe if missing."""
    if not STRIPE_SECRET:
        return jsonify({"error": "stripe_not_configured"}), 501

    user_id = _resolve_user_id(request)
    if not user_id:
        return jsonify({"error": "unauthorized"}), 401

    try:
        if SUPABASE:
            res = SUPABASE.table("profiles").select("subscription_id, subscription_status, subscription_period_end").eq("user_id", user_id).single().execute()
            data = getattr(res, "data", None) or (res.get("data") if isinstance(res, dict) else None)

            if data:
                subscription_id = data.get("subscription_id")
                status = data.get("subscription_status")
                period_end = data.get("subscription_period_end")

                if subscription_id and status in ("active", "cancelling"):
                    try:
                        sub = stripe.Subscription.retrieve(subscription_id)
                        stripe_status = getattr(sub, "status", None)

                        if stripe_status == "canceled" and status != "cancelled":
                            _update_subscription_status(user_id, None, "cancelled")
                            status = "cancelled"
                            subscription_id = None
                        elif not period_end:
                            period_end = getattr(sub, "current_period_end", None) or getattr(sub, "cancel_at", None)
                            if period_end:
                                _update_subscription_status(user_id, subscription_id, status, period_end)
                    except Exception:
                        current_app.logger.exception("Failed to fetch subscription from Stripe")

                return jsonify({
                    "subscription_id": subscription_id,
                    "status": status,
                    "period_end": period_end,
                }), 200
        return jsonify({"subscription_id": None, "status": None, "period_end": None}), 200
    except Exception:
        current_app.logger.exception("Failed to get subscription status")
        return jsonify({"error": "internal_error"}), 500


@stripe_bp.post("/subscription/cancel")
def cancel_subscription():
    """Cancel user's subscription."""
    if not STRIPE_SECRET:
        return jsonify({"error": "stripe_not_configured"}), 501

    user_id = _resolve_user_id(request)
    if not user_id:
        return jsonify({"error": "unauthorized"}), 401

    try:
        if not SUPABASE:
            return jsonify({"error": "database_not_configured"}), 501

        res = SUPABASE.table("profiles").select("subscription_id").eq("user_id", user_id).single().execute()
        data = getattr(res, "data", None) or (res.get("data") if isinstance(res, dict) else None)
        subscription_id = data.get("subscription_id") if data else None

        if not subscription_id:
            return jsonify({"error": "no_active_subscription"}), 400

        sub = stripe.Subscription.modify(subscription_id, cancel_at_period_end=True)
        period_end = getattr(sub, "current_period_end", None) or getattr(sub, "cancel_at", None)
        _update_subscription_status(user_id, subscription_id, "cancelling", period_end)

        return jsonify({"ok": True, "message": "Subscription will cancel at end of billing period", "period_end": period_end}), 200
    except stripe.error.StripeError:
        current_app.logger.exception("Stripe error cancelling subscription")
        return jsonify({"error": "stripe_error"}), 502
    except Exception:
        current_app.logger.exception("Failed to cancel subscription")
        return jsonify({"error": "internal_error"}), 500


@stripe_bp.post("/subscription/sync")
def sync_subscription():
    """Sync subscription status from Stripe (call after successful checkout)."""
    if not STRIPE_SECRET:
        return jsonify({"error": "stripe_not_configured"}), 501

    user_id = _resolve_user_id(request)
    if not user_id:
        return jsonify({"error": "unauthorized"}), 401

    body = request.get_json(silent=True) or {}
    session_id = body.get("session_id")

    if not session_id:
        return jsonify({"error": "missing_session_id"}), 400

    try:
        session = stripe.checkout.Session.retrieve(session_id)
        subscription_id = session.subscription
        mode = session.mode
        metadata = dict(session.metadata or {})

        if metadata.get("user_id") != user_id:
            current_app.logger.warning("Sync rejected: checkout session belongs to another user")
            return jsonify({"error": "forbidden"}), 403

        # "no_payment_required" covers fully discounted checkouts.
        if getattr(session, "payment_status", None) not in ("paid", "no_payment_required"):
            return jsonify({"error": "payment_not_completed", "message": "Payment has not been completed"}), 402

        if mode == "payment":
            try:
                credits = int(metadata.get("credits", "0") or 0)
            except Exception:
                credits = 0
            amount_total = int(session.amount_total or 0)

            already_processed = False
            if credits > 0:
                if SUPABASE:
                    try:
                        res = SUPABASE.table("purchases").select("id").eq("stripe_session_id", session_id).limit(1).execute()
                        already = getattr(res, "data", None) or (res.get("data") if isinstance(res, dict) else None)
                        if already:
                            already_processed = True
                    except Exception:
                        current_app.logger.exception("Failed idempotency check in sync")

                if not already_processed:
                    _grant_credits(user_id, credits, session_id, amount_total, "ONE_TIME_PURCHASE_SYNC")

            return jsonify({"ok": True, "credits_granted": credits if not already_processed else 0}), 200

        if not subscription_id:
            return jsonify({"error": "no_subscription_in_session"}), 400

        sub = stripe.Subscription.retrieve(subscription_id)
        period_end = getattr(sub, "current_period_end", None)

        _update_subscription_status(user_id, subscription_id, "active", period_end)

        try:
            credits = int(metadata.get("credits", "0") or 0)
        except Exception:
            credits = PACKS.get("pro", {}).get("credits", 10)
        amount_total = int(session.amount_total or 0)

        credits_granted = 0
        if credits > 0 and SUPABASE:
            try:
                res = SUPABASE.table("purchases").select("id").eq("stripe_session_id", subscription_id).limit(1).execute()
                already = getattr(res, "data", None) or (res.get("data") if isinstance(res, dict) else None)
                if not already:
                    _grant_credits(user_id, credits, subscription_id, amount_total, "SUBSCRIPTION_INITIAL")
                    credits_granted = credits
            except Exception:
                current_app.logger.exception("Failed to process credits in sync")

        return jsonify({"ok": True, "subscription_id": subscription_id, "status": "active", "period_end": period_end, "credits_granted": credits_granted}), 200
    except stripe.error.StripeError:
        current_app.logger.exception("Stripe error syncing subscription")
        return jsonify({"error": "stripe_error"}), 502
    except Exception:
        current_app.logger.exception("Failed to sync subscription")
        return jsonify({"error": "internal_error"}), 500


@stripe_bp.post("/redeem-promo")
def redeem_promo():
    """
    Redeem a promo code for 1 free credit.
    Body: { code: string }
    Valid codes are set via PROMO_CODES env var (comma-separated),
    Each user can redeem each code only once.
    """
    user_id = _resolve_user_id(request)
    if not user_id:
        return jsonify({"error": "unauthorized", "message": "Please log in to redeem a promo code"}), 401

    body = request.get_json(silent=True) or {}
    code = (body.get("code") or "").strip().upper()

    if not code:
        return jsonify({"error": "missing_code", "message": "Enter a promo code"}), 400
    if len(code) > 50:
        return jsonify({"error": "invalid_code", "message": "Invalid promo code"}), 400

    raw_codes = os.getenv("PROMO_CODES", "")
    valid_codes = {c.strip().upper() for c in raw_codes.split(",") if c.strip()}

    if not valid_codes:
        return jsonify({"error": "no_codes_configured", "message": "No promo codes are active right now"}), 400

    if code not in valid_codes:
        return jsonify({"error": "invalid_code", "message": "Invalid promo code"}), 400

    if not SUPABASE:
        return jsonify({"error": "database_not_configured"}), 501

    try:
        res = SUPABASE.table("promo_redemptions").select("id").eq("user_id", user_id).eq("code", code).limit(1).execute()
        already = getattr(res, "data", None) or (res.get("data") if isinstance(res, dict) else None)
        if already:
            return jsonify({"error": "already_redeemed", "message": "You've already used this promo code"}), 400
    except Exception:
        current_app.logger.exception("Failed to check promo redemption")
        return jsonify({"error": "internal_error"}), 500

    try:
        profile_check = SUPABASE.table("profiles").select("user_id").eq("user_id", user_id).execute()
        profile_data = getattr(profile_check, "data", None) or (profile_check.get("data") if isinstance(profile_check, dict) else None)
        if not profile_data:
            SUPABASE.table("profiles").insert({"user_id": user_id, "credits": 0}).execute()
    except Exception:
        pass

    try:
        SUPABASE.table("promo_redemptions").insert({"user_id": user_id, "code": code}).execute()
    except Exception:
        current_app.logger.exception("Failed to record promo redemption")
        return jsonify({"error": "internal_error"}), 500

    promo_id = f"promo_{code}_{user_id}"
    ok = _grant_credits(user_id, 1, promo_id, 0, "PROMO_CODE")
    if not ok:
        return jsonify({"error": "grant_failed", "message": "Could not apply credit, please contact support"}), 500

    return jsonify({"ok": True, "message": "1 free credit added to your account!"}), 200


@stripe_bp.post("/subscription/reactivate")
def reactivate_subscription():
    """Reactivate a subscription that was set to cancel at period end."""
    if not STRIPE_SECRET:
        return jsonify({"error": "stripe_not_configured"}), 501

    user_id = _resolve_user_id(request)
    if not user_id:
        return jsonify({"error": "unauthorized"}), 401

    try:
        if not SUPABASE:
            return jsonify({"error": "database_not_configured"}), 501

        res = SUPABASE.table("profiles").select("subscription_id, subscription_status").eq("user_id", user_id).single().execute()
        data = getattr(res, "data", None) or (res.get("data") if isinstance(res, dict) else None)
        subscription_id = data.get("subscription_id") if data else None
        status = data.get("subscription_status") if data else None

        if not subscription_id:
            return jsonify({"error": "no_subscription"}), 400

        if status != "cancelling":
            return jsonify({"error": "subscription_not_cancelling"}), 400

        sub = stripe.Subscription.retrieve(subscription_id)
        stripe_status = getattr(sub, "status", None)

        if stripe_status == "canceled":
            _update_subscription_status(user_id, None, "cancelled")
            return jsonify({"error": "subscription_already_cancelled", "message": "This subscription has ended. Please subscribe again."}), 400

        if stripe_status != "active":
            return jsonify({"error": "subscription_not_active", "message": f"Subscription status is {stripe_status}"}), 400

        stripe.Subscription.modify(subscription_id, cancel_at_period_end=False)
        _update_subscription_status(user_id, subscription_id, "active")

        return jsonify({"ok": True, "message": "Subscription reactivated"}), 200
    except stripe.error.InvalidRequestError as se:
        if "canceled" in str(se).lower():
            _update_subscription_status(user_id, None, "cancelled")
            return jsonify({"error": "subscription_already_cancelled", "message": "This subscription has ended. Please subscribe again."}), 400
        current_app.logger.exception("Stripe error reactivating subscription")
        return jsonify({"error": "stripe_error"}), 502
    except stripe.error.StripeError:
        current_app.logger.exception("Stripe error reactivating subscription")
        return jsonify({"error": "stripe_error"}), 502
    except Exception:
        current_app.logger.exception("Failed to reactivate subscription")
        return jsonify({"error": "internal_error"}), 500
