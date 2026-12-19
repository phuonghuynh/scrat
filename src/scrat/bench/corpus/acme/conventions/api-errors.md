---
title: API error format
type: note
permalink: acme/conventions/api-errors
tags: [acme, conventions, api]
---

# API error format

- Each API gives errors as JSON problem details (RFC 9457): `type`, `title`, `status`, `detail`, `instance`, and a
  stable `code` such as `ORDER_NOT_FOUND`.
- A client error is a 4xx. A 5xx is only for a fault of the server.
- A validation error is a 422 with a list `errors`, one item for each field.
- Never put a stack trace or SQL text in `detail`.
- The list of codes is `docs/errors.md` in orders-api.
