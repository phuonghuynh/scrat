---
title: DNS and TLS certificates
type: note
permalink: repos/github.com/acme/infra/dns-and-certs
tags: [acme, infra]
---

# DNS and TLS certificates

- The zone example.com is in the cloud DNS, set in `terraform/dns.tf`.
- TLS: cert-manager in the cluster with Let's Encrypt. It renews each certificate 30 days before the end date.
- A renewal that fails: run `kubectl describe certificate shop-example-com -n storefront`. The usual cause is the
  DNS-01 challenge record.
- The mobile app pins no certificate.
