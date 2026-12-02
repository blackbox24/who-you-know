# Who You Know

Project collaboration and milestone payments for African freelancers, built on Paystack for the #BuildWithPaystack challenge.

A client funds each milestone through Paystack Checkout. Who You Know tracks the funded principal on an escrow ledger and, when the client approves the work, pays the freelancer's mobile money or bank account with a Paystack Transfer. Either side can raise a dispute, which freezes the funds until an admin releases or refunds them.

## Paystack features used

| Feature | Where |
| --- | --- |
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
- The client pays the configured surcharge on top of the milestone principal. Only the principal is credited to escrow; the provider's actual processing fee is recorded separately. A fee shortfall queues an operations alert.
- If an admin refunds a disputed milestone, the resolution form explicitly asks whether to return the client surcharge. The selected surcharge amount is stored on the refund transaction and is preserved if a failed refund is retried.
- Milestone status can only move along the allowed paths in `Milestone.TRANSITIONS`, and every move writes an `ActivityLog` row.
- A failed transfer puts the milestone back to *Approved* and the money stays in escrow, so the payout can be retried.
- Disputes remain pending until a transfer or refund is confirmed. Failed refunds are available for review and retry from the Disputes admin; an unconfirmed refund is kept pending to prevent duplicate refunds.
- A reversed payout restores the escrow ledger and moves the milestone back to *Approved*. If it was a dispute release, that resolution returns to pending.
- A freelancer may withdraw, or a client cancel the project, only before any milestone is funded or submitted and after pending payments have settled. A funded or active milestone must be resolved through the dispute/payment flow.
- A milestone may be hard-deleted only while untouched and with no transaction, dispute, or activity history. A milestone with only failed/abandoned checkout history is cancelled instead; funded work and all financial records are retained.

## Escrow inactivity policy

- **No time-based refund or payout:** inactivity alone never authorizes an automatic refund or release. Escrow remains reserved until the parties agree on an outcome or an admin resolves a dispute, and the resulting Paystack movement is confirmed.
- **Work not submitted:** use the milestone due date as the expected completion date. If there is no due date, start the inactivity check 30 calendar days after funding. At that point, notify both parties and allow 7 calendar days to submit work, agree to a documented extension, or raise a dispute. If nobody responds, escalate for admin review; silence does not decide the outcome.
- **Submitted work awaiting client review:** give the client 7 calendar days from submission to approve, request changes, or raise a dispute. If there is no response, escalate for admin review; do not auto-approve, release, or refund.
- **Dispute response:** notify the other party when a dispute is opened and allow 7 calendar days for a response. An admin may then decide based on the available information. These response windows do not expire a dispute or authorize a refund/release; a missed response deadline does not itself determine who receives the funds. Keep funds frozen until an admin resolution and its payout or refund are confirmed.
- **Paystack reconciliation before money moves:** pending funding at least 60 minutes old is checked by `reconcile_pending_funding` (schedule hourly). Pending payouts/refunds and recent payouts are checked by `reconcile_pending_movements`; ambiguous results remain pending for manual review. `reconcile_paystack_balance` compares the Paystack available balance with outstanding escrow liabilities and alerts operations on a shortfall. Schedule all three commands in production.
- **Operational notices:** schedule `process_inactivity_notifications` regularly (for example every 15 minutes). It queues lifecycle and dispute notices, escalations, and delivers/retries the email outbox. Missed response windows escalate to staff; no timeout automatically releases or refunds funds.

## Payout modes

`PAYOUT_MODE=simulated` (local/test only): funding uses Paystack checkout, while payouts and refunds are recorded without calling Paystack and are labelled "(sim)" in the UI. Simulated mode is rejected when `DJANGO_DEBUG=False` or when a live Paystack secret key is configured.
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

## Authentication

Who You Know uses django-allauth for `/login/`, `/signup/`, email confirmation, password reset and change, and account email management. Sign in with either your username or email address. Email confirmation is mandatory; new accounts are not signed in until their address is confirmed. Existing accounts are not marked verified during migration: their first login sends a confirmation message to the email already on file.

Users can optionally enable an authenticator app (TOTP), recovery codes, and passkeys from **Security & MFA** in the account footer. Passkey sign-in is enabled. MFA enrollment is not mandatory for all users. Local email is written to the development console; production must use a configured SMTP provider so verification and password-reset links can be delivered.

To receive webhooks locally, expose port 8000 (for example with ngrok) and set the webhook URL in Paystack to `https://<host>/payments/webhooks/paystack/`.

GitHub Actions runs linting, Django checks, migrations, and the test suite against PostgreSQL.

## Deploy (Render / Railway)

Set `DATABASE_URL` (PostgreSQL), `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=False`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, an HTTPS `SITE_URL`, `PAYOUT_MODE=paystack`, the Paystack secret key, and `CLIENT_FEE_SCHEDULE`. Set `WHO_YOU_KNOW_CURRENCY` to `GHS` or `NGN`; `VAULTPAY_CURRENCY` remains accepted as a legacy fallback. The schedule format is `GHS:RATE_BPS:FIXED_MINOR:CAP_MINOR;NGN:RATE_BPS:FIXED_MINOR:CAP_MINOR`; values are minor currency units except the rate, which is basis points. Choose the schedule only after confirming current Paystack fees for your business, channels, and currencies. `RATE_BPS` is applied to the total charge, with the fixed fee added and the result capped by `CAP_MINOR` (zero means no cap). Configure `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` or `EMAIL_USE_SSL`, `DEFAULT_FROM_EMAIL`, and `OPS_EMAIL` for production notices and alerts. Startup fails when required production settings are absent or payout mode is simulated. The build command is `pip install -r requirements.txt && python manage.py collectstatic --noinput` and the start command is in the `Procfile`. Commit `static/css/app.css` so the host doesn't need Node.

Schedule `python manage.py reconcile_pending_funding` hourly, `python manage.py reconcile_pending_movements` at least hourly, `python manage.py reconcile_paystack_balance` daily, and `python manage.py process_inactivity_notifications` every 15 minutes. Paystack verification errors remain pending for a later run or manual review.
