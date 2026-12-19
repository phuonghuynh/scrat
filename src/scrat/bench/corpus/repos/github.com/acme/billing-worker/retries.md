---
title: Billing retries and idempotency
type: note
permalink: repos/github.com/acme/billing-worker/retries
tags: [acme, billing-worker]
---

# Billing retries and idempotency

- Each charge sends the idempotency key `order-<order id>-charge`. The provider gives the first result again for a
  key that it knows, so a retry never takes the money twice.
- A queue message gets 3 more tries after 30 seconds, 2 minutes and 10 minutes. Then it goes to the dead-letter
  queue `orders-events.dlq`.
- The on-call engineer checks the dead-letter queue each morning. `make replay-dlq` sends the messages again.
- The worker checks each callback of the provider with the keys of its JWKS endpoint.
