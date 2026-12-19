---
title: Outgoing webhooks to partners
type: note
permalink: repos/github.com/acme/orders-api/webhooks
tags: [acme, orders-api, api]
---

# Outgoing webhooks to partners

- Partners subscribe to the events `order.paid`, `order.shipped` and `order.cancelled`.
- Each call has the header `Acme-Signature`: an HMAC-SHA256 of the body with the secret of the partner.
- Retries: 5 tries after 1 minute, 5 minutes, 30 minutes, 2 hours and 12 hours. Then the subscription stops, and
  the partner gets a notice.
