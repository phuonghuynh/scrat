---
title: Secrets
type: note
permalink: acme/security/secrets
tags: [acme, security]
---

# Secrets

- Secrets live in the cloud secret manager. Kubernetes gets them through the External Secrets Operator.
- Never put a secret in git or in a CI log. For local work, `make secrets-dev` writes `.env.local` with dev values.
- Rotation: the PSP keys every 90 days, database passwords every 180 days. The runbook is
  `runbooks/rotate-secret.md` in the infra repo.
- A leaked key: revoke it first, then rotate it, then write an incident note.
