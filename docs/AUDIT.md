# Audit model

SQLite table `audit_events` is append-only.

| action | when |
|--------|------|
| `init` | `cr init` |
| `run_started` / `run_finished` | each pipeline run |
| `checkout_new` / `checkout_updated` | upsert |
| `queue_enqueued` | first time into pending_review |
| `queue_exists` | re-run saw the same checkout already queued |
| `queue_reopened` | upgraded decision reopened skipped/expired |
| `queue_mark` | human `cr queue mark` (also used when the pipeline auto-skips) |
| `queue_auto_skipped` | re-ingest downgraded an unsent `pending_review` / `approved` row because the new decision is not enqueueable (official SENT / still in cooling / recovered / other skip) |
| `ingest_error` / `score_error` | bad file or scorer exception; the run continues |

Query:

```bash
./bin/cr audit --limit 50
./bin/cr audit --checkout 900001
./bin/cr audit --run run_… --json
```

Payloads: `data/payloads/<id>.json`  
Drafts: `data/drafts/<id>.txt` (human review only; never auto-sent)  
Per-run ledger: `data/runs/<run_id>/ledger.md`

Ledger face values are opportunity / open-cart amounts, not recovered sales.
