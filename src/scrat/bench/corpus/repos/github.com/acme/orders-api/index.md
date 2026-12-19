---
title: Repository memory: github.com/acme/orders-api
type: note
permalink: repos/github.com/acme/orders-api/index
tags: [acme, orders-api]
---

# Repository memory: github.com/acme/orders-api

Project ID: https://github.com/acme/orders-api

- Python 3.12, FastAPI, SQLAlchemy, Alembic, Postgres 16. Redis for rate limits and caches.

## Notes

- Basic Memory: `bm_read` in `main`: `repos/github.com/acme/orders-api/data-model.md`
- Basic Memory: `bm_read` in `main`: `repos/github.com/acme/orders-api/rate-limits.md`
- Basic Memory: `bm_read` in `main`: `repos/github.com/acme/orders-api/webhooks.md`
- Basic Memory: `bm_read` in `main`: `acme/conventions/api-errors.md`
- Basic Memory: `bm_read` in `main`: `acme/conventions/database-migrations.md`

## Owner decisions

- [decision] 2026-08-20: partners use API keys, customers use JWTs.
