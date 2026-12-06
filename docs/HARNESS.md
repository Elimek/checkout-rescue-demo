# Checkout Rescue — Production Harness (200%)

**Timezone:** Asia/Hong_Kong for ops writeups; scorecard stamps both UTC and HKT.

## 中文

**生产 harness：黄金用例 + 红线 + 坏数据 + 幂等/队列 + 审计 + 打分板，一条命令全绿才算可演示。**

面试时不要只秀 happy path。先跑 `./bin/cr eval` 全绿，再 `cr status` + 打开一条人工草稿，证明这是可上线的增收基础设施，不是周末 demo。

## English

**Production harness: golden cases + redlines + bad-data/fuzz + idempotent queue + audit + scorecard — one command all-green before you demo.**

### What 200% means here

| Layer | What it proves |
|-------|----------------|
| Golden (≥12, now 20) | Scorer decisions + face USD match labeled fixtures (`evals/golden/`). Optional `expected.now` freezes the scorer clock so cooling / miss cases are not flaky. |
| Redlines | Drafts never invent `% off` / discount codes / free shipping / ETA; no send primitives in `cr_infra/` (`evals/REDLINES.md`). Never queue a follow-up inside the 12h official-email cooling window; never stack a second email on official SENT. |
| Schema | Ledger item / queue row / audit event contracts fail hard on invalid shape |
| Failure / fuzz | Corrupt JSON, $0, no email, all OOS, duplicate ids — pipeline does not crash; audit records ingest errors |
| State machine | `pending_review→approved→sent`, `pending→skipped`; illegal transitions rejected; re-ingest keeps `sent` |
| Audit | Every run + every mark writes `audit_events` |
| Scorecard | `evals/scorecard.md` + `evals/latest-scorecard.json` |

### One-command gate

```bash
./bin/cr eval     # scorecard only
./bin/cr test     # unittest + eval (same as `make test`)
```

Exit code **0** only when pass rate is **100%** across golden + redlines + schema + state + failure + audit.

### Official Shopify recovery layer

Checkout Rescue sits **on top of** Shopify's official abandoned-checkout email (typically sent ~10h after `createdAt`), it does not compete with it:

1. Within **12 hours** of `checkout.createdAt`: never queue a follow-up (`skip_cooling`) — let the official mail finish.
2. After 12h, if official mail was **SENT**: default do not follow up (`skip_official_sent`), even when the customer is UNSUBSCRIBED / NOT_SUBSCRIBED.
3. After 12h, if official mail is still unsent (`emailState` null / missing): human-draft queue (`rescue_ready` / `rescue_caution`) — the official-miss fill path.
4. If the checkout later **recovered** (`completedAt` / recovery state): `skip_recovered` (preferred over `skip_official_sent` when both apply).
5. Humans send; the system never auto-sends.

Re-ingest downgrade: a `pending_review` or unsent `approved` queue row whose new decision is not enqueueable is auto-marked `skipped` (stat `queue_auto_skipped`). Rows already marked `sent` are left untouched.

### Interview 2-min flow

See `demo/harness-demo.md`.
