---
title: Sales tax and VAT
type: note
permalink: repos/github.com/acme/billing-worker/tax
tags: [acme, billing-worker]
---

# Sales tax and VAT

- EU customers: VAT at the rate of the country of the customer (the OSS scheme). The rates are in
  `tax/rates_eu.yaml`; finance updates them each quarter.
- US customers: sales tax from the API of the tax provider, by ZIP code. When the API fails, the tax is 0 and the
  order gets a flag for finance.
- A business customer with a valid VAT ID: reverse charge, 0 percent.
- The worker computes the tax when it charges, and the invoice keeps it.
