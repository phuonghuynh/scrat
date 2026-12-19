---
title: Deploy process
type: note
permalink: acme/deploy
tags: [acme, deploy]
---

# Deploy process

- Each service deploys from `main` through CI: build the image, run the tests, push the image to the registry. Argo
  CD then syncs the cluster.
- orders-api uses blue-green deploys. The other services use rolling updates.
- Deploy window: weekdays from 09:00 to 16:00 local time. No deploy on Friday after 12:00.
- Rollback: `argocd app rollback <app>`. The on-call engineer approves a rollback in production.
- Schema changes run as a pre-deploy job: see acme/conventions/database-migrations.md.
- The mobile app has its own release train: see the mobile-app repo notes.
