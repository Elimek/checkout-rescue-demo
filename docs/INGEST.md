# Ingest format

The pipeline only reads local files. It does not call Shopify, SMTP, or a helpdesk API.

## File shape

Drop one Shopify-shaped abandoned-checkout object per file:

```
fixtures/seed/checkout-<numeric_id>.json
```

or, for a one-off run, any directory of `checkout-*.json`. A combined `abandoned-checkouts-batch.json` with a `nodes` array is also accepted.

Useful fields (see `fixtures/seed/` and `evals/golden/`):

- `id`, `name`, `createdAt`, `completedAt`
- `abandonedCheckoutUrl` — in this demo, fictional Kitwright URLs with **no** recover tokens
- `totalPriceSet.shopMoney { amount, currencyCode }`
- `customer.defaultEmailAddress.emailAddress` (synthetic `@example.com` here)
- `shippingAddress` / `billingAddress`
- `lineItems.nodes[]`: title, quantity, sku, product status, variant inventory
- Official recovery: `emailState`, `emailSentAt` at the top level or under `abandonment`

## Official recovery fields

The scorer uses official-mail state to layer on Shopify’s ~10-hour abandoned-checkout email:

- `emailState` missing or null = not known to be SENT (treat as a possible official miss after the 12h cooling window)
- `emailState` = `SENT` (including when the customer is unsubscribed) → `skip_official_sent`
- `completedAt` or recovery state → `skip_recovered`

## Safety

- Read-only snapshots only. Do not mutate checkouts or orders.
- Do not commit production ingest, customer PII, or `recover?key=` URLs into this repository.
