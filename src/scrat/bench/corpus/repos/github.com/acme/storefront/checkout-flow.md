---
title: Storefront checkout flow
type: note
permalink: repos/github.com/acme/storefront/checkout-flow
tags: [acme, storefront]
---

# Storefront checkout flow

- Steps: cart, address, shipping, payment, confirmation.
- Payment: the storefront asks orders-api for a session (`POST /v1/checkout/sessions`) and shows the hosted card form
  of the payment provider. Card numbers never reach our servers (PCI SAQ A).
- After the payment, the provider sends the browser to `/checkout/return`. The page asks `GET /v1/orders/{id}` until
  the status is `paid`, for 30 seconds at most.
- Apple Pay is behind the flag `checkout.apple-pay`.
