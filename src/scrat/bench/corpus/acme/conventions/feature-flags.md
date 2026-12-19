---
title: Feature flags
type: note
permalink: acme/conventions/feature-flags
tags: [acme, conventions]
---

# Feature flags

- Flags live in Unleash, in our cluster. Name form: `area.feature`, for example `checkout.apple-pay`.
- Gradual rollout: the strategy `gradualRollout` with stickiness on the user ID, in steps of 10, 50 and 100 percent.
- A flag goes away within 30 days after 100 percent: make the clean-up ticket when you make the flag.
- The mobile app reads the flags at start and keeps them for one hour.
