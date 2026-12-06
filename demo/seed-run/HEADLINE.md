# Checkout Rescue demo — synthetic seed proof

**Timezone:** Asia/Hong_Kong. Generated from offline `fixtures/seed` with `--now 2026-11-10T08:00:00Z`.

All checkouts, emails, and recover URLs are fictional (Kitwright / `@example.com`).
**Face-value totals are opportunity / open-cart amounts, not recovered sales.**

## Proof

| Step | Result |
|------|--------|
| `cr init` | local `data/cr.sqlite` created (gitignored) |
| `cr run --from-dir fixtures/seed --now 2026-11-10T08:00:00Z` | `run=run_20261126T101404Z_9880df scored=13 ready=3 caution=4 face_usd=792.0 enqueued=7 pending_review=7 (idempotent_exists=0) cooling=0 official_sent=3 official_miss=10 recovered=1 auto_skipped=0` |
| `cr queue mark 900001 --status sent --note "synthetic demo mark — not a real send"` | status=`sent`; audit `queue_mark` recorded. This is a human mark, not an agent send. |
| Re-run same dir with the same `--now` | `run=run_20261126T101404Z_f82da3 scored=13 ready=3 caution=4 face_usd=792.0 enqueued=0 pending_review=6 (idempotent_exists=7) cooling=0 official_sent=3 official_miss=10 recovered=1 auto_skipped=0` — **no duplicate queue rows**; the sent row is preserved |

## After mark + idempotent re-run

```
db=./data/cr.sqlite
checkouts=13  pending_review=6  pending_face_usd=693.0  face_usd_all_recoverable=792.0
queue={'pending_review': 6, 'sent': 1}  latest_run=run_20261126T101404Z_f82da3
```

`pending_face_usd` and `face_usd_all_recoverable` are opportunity amounts still sitting in (or previously scored for) the queue, not GMV already recovered.

## Safety

- Never auto-send
- Never invent discount / ETA
- Never mutate Shopify checkouts or orders
- Drafts are for human review only
