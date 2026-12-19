---
title: Repository memory: github.com/acme/storefront
type: note
permalink: repos/github.com/acme/storefront/index
tags: [acme, storefront]
---

# Repository memory: github.com/acme/storefront

Project ID: https://github.com/acme/storefront

- Next.js 15, TypeScript, React Server Components. It calls orders-api only.
- Hosting: the cluster, behind the CDN for static files and images.

## Notes

- Basic Memory: `bm_read` in `main`: `repos/github.com/acme/storefront/checkout-flow.md`
- Basic Memory: `bm_read` in `main`: `repos/github.com/acme/storefront/i18n.md`
- Basic Memory: `bm_read` in `main`: `acme/architecture.md`

## Owner decisions

- [decision] 2026-10-02: product images come through the image CDN, resized at the edge.
