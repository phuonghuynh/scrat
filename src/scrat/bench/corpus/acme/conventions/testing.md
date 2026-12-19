---
title: Testing
type: note
permalink: acme/conventions/testing
tags: [acme, conventions]
---

# Testing

- Python services: pytest. orders-api has a coverage gate of 80 percent.
- storefront: Playwright for end-to-end tests of checkout and search.
- mobile-app: Detox on one iOS and one Android simulator.
- Contract tests between storefront and orders-api with Pact. A broken contract stops the deploy.
