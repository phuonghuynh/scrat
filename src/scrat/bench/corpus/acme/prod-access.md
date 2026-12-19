---
title: Production access
type: note
permalink: acme/prod-access
tags: [acme, security, ops]
---

# Production access

- Nobody needs a shell on a production node. People and agents read production through tools.
- Logs and dashboards: Grafana, with the single sign-on account. Agents use the Grafana API token of the group
  `agents-read`.
- Kubernetes: the role `prod-readonly` allows `get`, `describe` and `logs`. It does not allow `exec`, `delete`,
  `scale` or `rollout restart`.
- SQL: read-only queries go to the replica `orders-replica` with the role `readonly`, through `make db-replica`.
- An agent only reads. A restart, a scale change, a config change or a data fix in production needs the approval of
  the on-call engineer, who also runs it.
