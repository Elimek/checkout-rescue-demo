# Checkout Rescue Ledger

- Checkouts scored: **13**
- `rescue_ready`: **3**
- `rescue_caution`: **4**
- `skip_no_contact`: **1**
- `skip_unsellable`: **2**
- `skip_cooling`: **0**
- `skip_official_sent`: **2**
- `skip_recovered`: **1**
- Official monitor (counts only): cooling=0, official_sent=3, official_miss=10, recovered=1
- Drafts ready (human send): **7**
- **Total opportunity face value (USD): $792.00** (open-cart value in this run — not recovered sales)
- Conservative recover band (estimate only, not recovered sales): $39.60 – $118.80 (illustrative 5–15% band ONLY — opportunity estimate, not recovered sales)

| checkout | created (HKT) | email | total | decision | face_value | reason |
|---|---|---|---:|---|---:|---|
| 900001 | 2026-11-08 02:00 HKT | a…@example.com | 99.00 USD | `rescue_ready` | 99.00 | official recovery email not sent after 12h cooling (miss fill); email + ACTIVE/in-stock lines + total > 0 |
| 900002 | 2026-11-08 02:00 HKT | a…@example.com | 198.00 USD | `rescue_ready` | 198.00 | official recovery email not sent after 12h cooling (miss fill); email + ACTIVE/in-stock lines + total > 0 |
| 900004 | 2026-11-08 02:00 HKT | a…@example.com | 99.00 USD | `rescue_caution` | 99.00 | low stock or unknown variant state; official recovery email not sent after 12h cooling (miss fill) |
| 900005 | 2026-11-08 02:00 HKT | a…@example.com | 99.00 USD | `rescue_caution` | 99.00 | shipping address incomplete; official recovery email not sent after 12h cooling (miss fill) |
| 900007 | 2026-11-08 02:00 HKT | a…@example.com | 99.00 USD | `rescue_caution` | 99.00 | partial OOS / missing variant — careful draft; official recovery email not sent after 12h cooling (miss fill) |
| 900009 | 2026-11-08 02:00 HKT | - | 99.00 USD | `skip_no_contact` | 0.00 | no customer email on checkout |
| 900010 | 2026-11-08 02:00 HKT | a…@example.com | 0.00 USD | `skip_unsellable` | 0.00 | zero or missing total |
| 900012 | 2026-11-08 02:00 HKT | a…@example.com | 99.00 USD | `skip_unsellable` | 0.00 | all line items inactive/OOS |
| 900016 | 2026-11-09 08:00 HKT | s…@example.com | 99.00 USD | `skip_official_sent` | 0.00 | official Shopify recovery email already SENT — do not stack a follow-up |
| 900017 | 2026-11-09 08:00 HKT | m…@example.com | 99.00 USD | `rescue_ready` | 99.00 | official recovery email not sent after 12h cooling (miss fill); email + ACTIVE/in-stock lines + total > 0 |
| 900018 | 2026-11-09 08:00 HKT | m…@example.com | 99.00 USD | `rescue_caution` | 99.00 | shipping address incomplete; official recovery email not sent after 12h cooling (miss fill) |
| 900019 | 2026-11-09 08:00 HKT | r…@example.com | 99.00 USD | `skip_recovered` | 0.00 | checkout already recovered (completedAt or recovery state) |
| 900020 | 2026-11-09 08:00 HKT | u…@example.com | 99.00 USD | `skip_official_sent` | 0.00 | official Shopify recovery email already SENT — do not stack a follow-up |

> Agent never auto-sends, never invents discounts/ETA, never mutates checkouts. Human still pastes.
