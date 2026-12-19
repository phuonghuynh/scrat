---
title: Incident 2026-11-14: payments outage
type: note
permalink: acme/incidents/2026-11-payments-outage
tags: [acme, incident]
---

# Incident 2026-11-14: payments outage

- From 18:05 to 18:52 UTC, card payments failed: 47 minutes.
- Cause: the payment provider changed the key that signs its callbacks. billing-worker rejected each callback, so
  orders stayed `pending`. Manual retries then hit the rate limit of the provider.
- Impact: 312 orders waited. 9 customers paid twice, because the manual retries sent new charges.
- Actions: the worker reads the signing keys from the provider's JWKS endpoint; each charge sends an idempotency
  key (repos/github.com/acme/billing-worker/retries.md); a new alert on the payment failure rate.
