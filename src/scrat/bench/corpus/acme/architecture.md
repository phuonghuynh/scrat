---
title: Acme architecture
type: note
permalink: acme/architecture
tags: [design-hub, acme]
---

# Acme architecture

## Summary

Acme sells home coffee gear online. Four services make the shop: the storefront web app, the orders API, the billing
worker and the mobile app. One Postgres database holds the orders, and a message queue connects the API and the worker.

## Services

- storefront (Next.js): the web shop at shop.example.com. It calls the orders API only and never reads the database.
- orders-api (Python, FastAPI): the customer and partner API at api.example.com. It owns the orders database and
  publishes the events `order.placed` and `order.cancelled` to the queue `orders-events`.
- billing-worker (Python): reads the queue `orders-events`, charges cards through the payment provider, writes
  invoices and computes tax.
- mobile-app (React Native): iOS and Android. It uses the same API as the storefront.

## Data flow

storefront or mobile-app → orders-api → Postgres (orders, line items) → queue `orders-events` → billing-worker →
payment provider. The worker writes payments and invoices back through internal endpoints of orders-api.

## Platform

One Kubernetes cluster in one cloud region, built with Terraform in the infra repo. Argo CD deploys each service.

## Connections

- Deploys: acme/deploy.md. Production access: acme/prod-access.md. Logs and metrics: acme/observability.md.
