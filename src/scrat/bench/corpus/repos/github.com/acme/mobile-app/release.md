---
title: Mobile release
type: note
permalink: repos/github.com/acme/mobile-app/release
tags: [acme, mobile-app]
---

# Mobile release

- A release train every second Tuesday, with the tag `mobile-vX.Y.Z` on `main`.
- EAS Build makes the iOS and Android builds. EAS Submit sends them to TestFlight and to the internal track of
  Google Play.
- QA tests on TestFlight for 2 days. Then a phased release goes from 10 to 100 percent of users in 7 days.
- A hotfix of JavaScript only: an over-the-air update with EAS Update. A native change needs a new store build.
