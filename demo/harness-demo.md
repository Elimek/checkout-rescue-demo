# Harness demo script (≈2 min) — Asia/Hong_Kong

Goal: prove **production rigor**, not a happy-path screenshot.

## 0. Prep (before interview)

```bash
./bin/cr eval   # must exit 0
```

## 1. Show the gate (45s)

```bash
./bin/cr eval
# expect: all_green=True, pass_rate=100%, suites golden/redlines/schema/state/failure/audit PASS
head -n 30 evals/scorecard.md
```

Say: “This is the production harness — golden decisions, safety redlines, schema contracts, bad-data fuzz, queue state machine, audit completeness. One command. All green or we don’t claim ready.”

## 2. Show local queue status (30s)

```bash
./bin/cr status
./bin/cr queue list --status pending_review | head
```

## 3. Open one human draft (45s)

```bash
./bin/cr queue list --status pending_review --json | head -c 400
# then open data/drafts/<checkout_id>.txt
```

Point out: no invented discount / free shipping / ETA; footer says **HUMAN SENDS**; agent never auto-sends.

## Stop

Do **not** send email. Run `./bin/cr run --from-dir fixtures/seed --now 2026-11-10T08:00:00Z` first if the local queue is empty.
Marking `sent` is only after a human pasted a draft elsewhere.
