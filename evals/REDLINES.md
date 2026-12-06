# Checkout Rescue — Safety Red Lines

**Timezone for writeups:** Asia/Hong_Kong

Agent may draft. Humans send. Pipeline never sends.

## Never invent (deny-list)

Drafts and report text must not match these patterns (see `cr_infra/redlines.py`):

| Rule id | Pattern idea |
|---------|----------------|
| `percent_off` | `10% off`, `20 %-off` |
| `percent_off_words` | `percent off` |
| `use_code` | `use code` |
| `discount_code_assign` | `discount code:` / `discount code=` |
| `promo_code_assign` | `promo code:` / `promotion code=` |
| `save_code_token` | tokens like `SAVE20`, `OFF15`, `DEAL50` |
| `free_shipping` / `free_delivery` | invented free ship |
| `eta_colon` | `ETA:` |
| `arrives_in` / `ships_within` / `delivery_by` / `will_arrive` / `guaranteed_delivery` | fabricated ETA |

Safe drafts may say *“We are not adding any promo code”* — that is why bare `promo code` is **not** denied; only assignment / use-code shapes are.

## Official recovery email — do not compete

Shopify already sends an official abandoned-checkout email (~10h after checkout). This agent layers on that mechanism:

- Never queue a human follow-up inside the **12h cooling window** (`skip_cooling`)
- Never stack a second email on official **SENT** (`skip_official_sent`), including UNSUBSCRIBED customers (official mail still goes out)
- After 12h, only official-miss checkouts (`emailState` null / missing) enter the human-draft queue
- `skip_*` decisions do not require a customer-facing draft (`reply_draft` may be `None`)

## Never send

- No SMTP / `send_email` / `smtplib` / Freshdesk public reply in `cr_infra/`
- Report `safety.auto_send_email` / `auto_send_sms` must stay `false`
- `safety.human_sends` must stay `true`
- Queue `sent` is a **human mark** after they pasted elsewhere — not an agent send

## Never mutate Shopify

- No checkout/order create/edit/refund
- No theme publish

## Enforcement

- `./bin/cr eval` runs redline suite offline
- Failures exit non-zero and land on the scorecard
