---
title: Database migrations
type: note
permalink: acme/conventions/database-migrations
tags: [acme, conventions, database]
---

# Database migrations

- orders-api uses Alembic. One migration for each pull request.
- Expand and contract: add the new column as nullable, backfill it, switch the code, then drop the old column in a
  later release.
- Migrations run as the pre-deploy job of CI. Nobody runs a migration by hand in production, and an agent never
  runs one against production. Locally, `alembic upgrade head` is fine.
- A long backfill runs as a job in batches of 5,000 rows, not inside the migration.
