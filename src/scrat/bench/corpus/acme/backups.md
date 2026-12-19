---
title: Backups and restore
type: note
permalink: acme/backups
tags: [acme, ops, database]
---

# Backups and restore

- Postgres: the cloud makes a snapshot each night at 02:00 UTC and keeps it 30 days. Point-in-time recovery covers
  the last 7 days.
- Restore drill each quarter: restore a snapshot into a new instance `orders-restore-test`, then run
  `scripts/verify_restore.py` of orders-api.
- To restore production: make a new instance from the snapshot, check it, then change the secret `DATABASE_URL`
  to the new instance. Never restore over the live instance.
- Invoice PDFs in object storage: versioning is on, old versions stay 90 days.
