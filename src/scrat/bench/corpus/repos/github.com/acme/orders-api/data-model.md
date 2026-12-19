---
title: Orders data model
type: note
permalink: repos/github.com/acme/orders-api/data-model
tags: [acme, orders-api, database]
---

# Orders data model

- Tables: `orders` (id uuid, customer_id, status, total_cents, currency, created_at), `order_items` (order_id, sku,
  quantity, unit_price_cents), `customers`, `payments` (order_id, provider_ref, status, idempotency_key),
  `invoices`, `device_tokens`.
- Order states: `pending` → `paid` → `fulfilled`, or `cancelled`, or `refunded`.
- Money is an integer number of cents. The currency is an ISO 4217 code.
- The models are in `app/models/`. The schema changes only through Alembic.
