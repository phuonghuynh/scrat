---
title: API rate limits
type: note
permalink: repos/github.com/acme/orders-api/rate-limits
tags: [acme, orders-api, api]
---

# API rate limits

- Public endpoints: 60 requests per minute for each IP address.
- Partner API keys: 600 requests per minute for each key, with a burst of 100. A partner can ask for more.
- The limits use a sliding window in Redis: `app/middleware/ratelimit.py`.
- Over the limit, the answer is a 429 with the header `Retry-After`.
