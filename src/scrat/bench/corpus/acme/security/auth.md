---
title: Authentication and roles
type: note
permalink: acme/security/auth
tags: [acme, security]
---

# Authentication and roles

- Customers sign in with a password or with Google, through the auth module of orders-api: a JWT access token for
  15 minutes and a refresh token for 30 days. The storefront keeps them in HTTP-only cookies.
- Staff use the admin pages through single sign-on (OIDC) with the company identity provider. Roles: `support`,
  `finance`, `admin`. Two-factor sign-in is required.
- Partners use one API key each, with scopes.
