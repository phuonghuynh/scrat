---
title: Push notifications
type: note
permalink: repos/github.com/acme/mobile-app/push-notifications
tags: [acme, mobile-app]
---

# Push notifications

- The Expo push service sends to APNs and FCM.
- The app registers its push token at sign-in and at each start. orders-api keeps it in `device_tokens`.
- An old or wrong token: the push service answers `DeviceNotRegistered`, and orders-api deletes the token. The app
  registers a new token at its next start.
- Android 13 and later: the app asks for the notification permission at the first order, not at the first start.
