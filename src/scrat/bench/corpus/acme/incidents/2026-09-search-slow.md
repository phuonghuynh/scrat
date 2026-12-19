---
title: Incident 2026-09-02: slow product search
type: note
permalink: acme/incidents/2026-09-search-slow
tags: [acme, incident]
---

# Incident 2026-09-02: slow product search

- The product search of the storefront had a p99 of 4 seconds for two hours.
- Cause: no trigram index on `products.name` after a table rebuild.
- Fix: a GIN trigram index in migration 0142 of orders-api, and a test that checks the index.
