---
title: Repository memory: github.com/acme/billing-worker
type: note
permalink: repos/github.com/acme/billing-worker/index
tags: [acme, billing-worker]
---

# Repository memory: github.com/acme/billing-worker

Project ID: https://github.com/acme/billing-worker

- Python worker. It reads the queue `orders-events` (RabbitMQ).
- Jobs: a charge on `order.placed`, a refund on `order.cancelled`, the invoice PDF after a payment, and the order
  confirmation mail after a payment, through the mail service.

## Notes

- Basic Memory: `bm_read` in `main`: `repos/github.com/acme/billing-worker/retries.md`
- Basic Memory: `bm_read` in `main`: `repos/github.com/acme/billing-worker/tax.md`
- Basic Memory: `bm_read` in `main`: `acme/architecture.md`
