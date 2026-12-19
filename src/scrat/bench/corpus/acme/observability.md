---
title: Observability
type: note
permalink: acme/observability
tags: [acme, ops]
---

# Observability

- Logs: Loki, 14 days. A Grafana query for one service: `{app="orders-api"} |= "error"`.
- Metrics: Prometheus, one dashboard for each service. SLO of orders-api: p99 under 300 ms and an error rate under
  0.5 percent over 30 days.
- Traces: OpenTelemetry to Tempo, 10 percent of requests.
- Alerts: Alertmanager sends them to the pager (acme/on-call.md) and to the channel of the team.
