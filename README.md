# Checkout Rescue (demo)

Offline scoring, a human review queue, an append-only audit log, and a one-command eval harness for abandoned-checkout follow-ups.

**Drafts are written for a human to review and send. The system never emails, texts, or posts a public reply on its own.** Queue status `sent` is a human mark after someone pasted a draft elsewhere — it is not an agent send.

Sample fixtures use a fictional specialty shop, **Kitwright** (`shop.kitwright.example`), and synthetic `@example.com` addresses. Face-value totals in ledgers and status lines are **opportunity / open-cart amounts**, not recovered GMV or “already saved sales.”

This is a sanitized, standalone fictional demo. It is not a dump of any store’s checkouts, customers, or credentials.

## What it does

```
ingest JSON snapshots → score → human draft queue → audit log
```

It layers **on top of** Shopify’s official abandoned-checkout email instead of competing with it:

1. Within **12 hours** of `createdAt`, do not queue a follow-up (`skip_cooling`).
2. After 12h, if official mail was **SENT**, do not stack a second email (`skip_official_sent`).
3. After 12h, if official mail is still unsent, enqueue a **human-review draft** (`rescue_ready` / `rescue_caution`).
4. If the checkout later recovered (`completedAt` / recovery state), skip it (`skip_recovered`).

Hard rules, also enforced by `./bin/cr eval`:

- Never auto-send email, SMS, or helpdesk public replies
- Never invent discounts, promo codes, free shipping, or ETAs
- Never mutate Shopify checkouts or orders

## Requirements

- Python 3.10+ (standard library only — no pip packages required)

## Quick start

```bash
cd checkout-rescue-demo
./bin/cr init
./bin/cr run --from-dir fixtures/seed --now 2026-11-10T08:00:00Z
./bin/cr status
./bin/cr queue list --status pending_review
./bin/cr ledger --run latest
./bin/cr audit --limit 30
```

Open a draft under `data/drafts/<checkout_id>.txt`. The footer says **HUMAN SENDS**. Then, only after a human actually sent it elsewhere:

```bash
./bin/cr queue mark 900001 --status sent --note "human sent — demo only"
```

Re-running the same folder is idempotent: existing queue rows are not duplicated, and a row already marked `sent` stays `sent`.

`data/` is gitignored. Do not add real abandoned-checkout dumps, recover URLs with tokens, customer emails, or shop credentials.

## Eval harness

```bash
./bin/cr eval    # golden cases, redlines, schema, fuzz, queue state machine, audit
./bin/cr test    # unittest + eval (same as make test)
```

Exit code 0 only when every suite is green. Details: [`docs/HARNESS.md`](docs/HARNESS.md), redlines: [`evals/REDLINES.md`](evals/REDLINES.md), a short interview script: [`demo/harness-demo.md`](demo/harness-demo.md).

A checked-in scorecard, if present, is from this synthetic tree. Face values in it are opportunity amounts from fixtures, not production results.

## Layout

| Path | Role |
|------|------|
| `bin/cr` | CLI (`init`, `run`, `queue`, `ledger`, `audit`, `status`, `eval`, `test`) |
| `helpers/rescue.py` | Scoring and draft generation (source of truth) |
| `src/cr_infra/` | SQLite state, queue, audit, pipeline, eval |
| `fixtures/seed/` | Synthetic Shopify-shaped abandoned-checkout JSON |
| `evals/golden/`, `evals/fuzz/` | Labeled fixtures for the harness |
| `data/` | Local runtime only (gitignored) |
| `docs/` | Harness, runbook, audit model, ingest format |

## Talking about the numbers

- **Opportunity face value** = sum of open-cart totals for `rescue_ready` and `rescue_caution` in that run.
- A 5–15% “recover band” in the ledger is an illustrative estimate only. Do not present it as recovered sales, conversion, or a guaranteed benefit.
- Production workplace results, if discussed at all, belong in a private conversation — not in this repository.

## License / use

This demo is for portfolio and interview use. It is not a hosted product and is not wired to a live shop.
