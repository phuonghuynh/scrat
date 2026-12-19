---
title: On-call
type: note
permalink: acme/on-call
tags: [acme, ops]
---

# On-call

- Each week has one primary and one secondary engineer. The handover is on Monday at 10:00.
- Pages: an SLO burn alert, a payment failure rate over 2 percent for 10 minutes, a queue lag over 5 minutes.
- Escalation: the primary has 10 minutes to answer, then the secondary has 10 minutes, then the engineering manager
  gets the page.
- Between 22:00 and 07:00 only critical alerts page. Other alerts wait for the morning.
- Runbooks are in the infra repo, folder `runbooks/`.
