---
title: Cloud cost
type: note
permalink: repos/github.com/acme/infra/cost
tags: [acme, infra]
---

# Cloud cost

- The monthly budget is 9,000 USD, with an alert at 80 percent.
- The largest parts: the Kubernetes nodes (55 percent), the managed Postgres (20 percent), network egress (10
  percent).
- November 2026 cost 18 percent more: nobody deleted the load test cluster after the Black Friday tests.
  `make cost-report` lists the resources by tag.
- Each resource has the tags `service` and `owner`. A resource with no tags is deleted after 14 days.
