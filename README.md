# VaultPay

Escrow and milestone payments for African freelancers, built on Paystack for the #BuildWithPaystack challenge.

A client funds each milestone through Paystack Checkout. VaultPay holds the money on an escrow ledger and, when the client approves the work, pays the freelancer's mobile money or bank account with a Paystack Transfer. Either side can raise a dispute, which freezes the funds until an admin releases or refunds them.

## Paystack features used
| Feature | Where |
|---|---|
| Transaction Initialize + Verify (Checkout) | `apps/payments/services.py` → `start_funding`, `confirm_funding` |
| Webhooks (HMAC-SHA512 verified, deduplicated) | `apps/payments/webhooks.py` |
| Transfer Recipients (MoMo `mobile_money`, Ghana bank `ghipss`, Nigeria `nuban`) | `apps/accounts/views.py` |
| Transfers (with idempotent `reference`) | `release_milestone` |
| Refunds | `refund_milestone` |

Events handled: `charge.success`, `transfer.success`, `transfer.failed`, `transfer.reversed`, `refund.processed`, `refund.failed`.

## How the money stays safe
- Amounts are integers in pesewas/kobo, never floats.
- A milestone only counts as funded after a server-side verify call or a signed webhook confirms it, and only if the amount and currency match. The redirect alone is never enough.
- Every confirmation locks the Transaction row (`select_for_update`) and checks it first, so duplicate webhooks, or a webhook racing the callback, can't credit escrow twice. This is tested.
- Only one pending funding attempt per milestone is allowed; database constraints also reject non-positive milestone/transaction amounts and ledger entries with the wrong sign.
- Escrow balance = the sum of append-only `LedgerEntry` rows for that milestone.
- Milestone status can only move along the allowed paths in `Milestone.TRANSITIONS`, and every move writes an `ActivityLog` row.
- A failed transfer puts the milestone back to *Approved* and the money stays in escrow, so the payout can be retried.
- Disputes remain pending until a transfer or refund is confirmed. Failed refunds are available for review and retry from the Disputes admin; an unconfirmed refund is kept pending to prevent duplicate refunds.
- A reversed payout restores the escrow ledger and moves the milestone back to *Approved*. If it was a dispute release, that resolution returns to pending.
- A freelancer may withdraw, or a client cancel the project, only before any milestone is funded or submitted and after pending payments have settled. A funded or active milestone must be resolved through the dispute/payment flow.
- A milestone may be hard-deleted only while untouched and with no transaction, dispute, or activity history. A milestone with only failed/abandoned checkout history is cancelled instead; funded work and all financial records are retained.

## Payout modes
`PAYOUT_MODE=simulated` (default): funding uses real Paystack test checkout, while payouts and refunds are recorded without calling Paystack and are labelled "(sim)" in the UI.
`PAYOUT_MODE=paystack`: real Transfers and Refunds. Paystack only offers Transfers to **Registered Businesses**, and fully automatic payouts need transfer OTP turned off (Dashboard → Developers → Transfer approvals).

## Run locally
```bash
uv sync --all-groups
npm install && npm run css        # builds static/css/app.css (Tailwind)
cp .env.example .env              # add your Paystack test keys, then export them
uv run python manage.py migrate
uv run python manage.py seed_demo_data  # local demo users/projects; prints new account passwords
uv run python manage.py runserver
uv run pytest
```
The seed command creates one superuser, four clients, five freelancers, and two projects with a milestone for each client. It only runs when `DEBUG=True`; use `--password` to set a shared password for newly created demo accounts.
`uv run python manage.py reconcile_pending_funding` verifies pending checkouts older than one hour with Paystack; it never expires a transaction based on age alone.

To receive webhooks locally, expose port 8000 (for example with ngrok) and set the webhook URL in Paystack to `https://<host>/payments/webhooks/paystack/`.

GitHub Actions runs linting, Django checks, migrations, and the test suite against PostgreSQL.

## Deploy (Render / Railway)
Set `DATABASE_URL`, `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=False`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, `SITE_URL`, and the Paystack keys. The build command is `pip install -r requirements.txt && python manage.py collectstatic --noinput` and the start command is in the `Procfile`. Commit `static/css/app.css` so the host doesn't need Node.
Schedule `python manage.py reconcile_pending_funding` hourly in the deployment platform to recover abandoned checkouts; Paystack verification errors leave transactions pending for the next run.
