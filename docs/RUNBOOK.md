# Checkout Rescue — Offline runbook

Timezone for writeups: Asia/Hong_Kong.

## Red lines

- **A human sends.** The system never emails, texts, or posts helpdesk public replies.
- Never invent discounts, promo codes, free shipping, or ETAs.
- Never create, edit, or refund Shopify orders; never mutate checkouts.
- Layer on official Shopify recovery — do not compete with it: no follow-up inside 12 hours of checkout creation; if official mail was SENT, do not stack a second email; only official-miss (unsent after 12h) enters the human-draft queue.

## Demo flow

```bash
./bin/cr init
./bin/cr run --from-dir fixtures/seed --now 2026-11-10T08:00:00Z
./bin/cr status
./bin/cr queue list --status pending_review
```

1. Open a draft under `data/drafts/<checkout_id>.txt`.
2. A human pastes it into a normal sales channel **themselves**, if they choose to send it.
3. Mark the outcome:

```bash
./bin/cr queue mark <checkout_id> --status sent --note "human sent"
# or: approved | skipped | expired
```

4. Inspect the trail:

```bash
./bin/cr ledger --run latest
./bin/cr audit --limit 30
./bin/cr audit --checkout <id>
```

`--now` freezes the scorer clock so fixture age and the 12h cooling window stay reproducible. Without it, carts older than 72 hours are scored `rescue_caution` (age).

`pending_face_usd` and ledger totals are opportunity amounts, not recovered GMV.

## Live ingest (optional, read-only)

This demo package does not include a live Shopify connector. If you point it at your own snapshots, follow [`INGEST.md`](INGEST.md): write Shopify-shaped `checkout-*.json` files into a folder, then `./bin/cr run --from-dir <folder>`. Do not commit real customer emails, recover tokens, or shop credentials.

## Stop

Do not send mail from this tool. There is no send command.
