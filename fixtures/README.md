# Synthetic fixtures

All checkouts here and under `evals/golden/` / `evals/fuzz/` are fictional.

- Shop: Kitwright (`shop.kitwright.example`)
- Emails: `@example.com` only
- IDs: `900001`–`900020` and fuzz `800005`
- Recover URLs have no tokens or production shop domains

`seed/` is a time-stable batch for `./bin/cr run --from-dir fixtures/seed`. It omits the cooling-window golden case, which is only meaningful when the scorer clock is frozen (see `evals/golden/15_skip_cooling/expected.json`).

Face-value totals from these files are opportunity amounts, not recovered sales.

Recommended demo command (freezes cart age and the 12h cooling window):

```bash
./bin/cr run --from-dir fixtures/seed --now 2026-11-10T08:00:00Z
```

