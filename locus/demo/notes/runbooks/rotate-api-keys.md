---
type: runbook
date: 2026-02-18
tags: [security, payments, credentials]
---
# RB-03: Rotating third-party credentials

Some vendors issue credentials that expire. This runbook covers the payment provider and the map provider.

## Schedule

- Payment provider secret: expires every 90 days. Renew it at least 7 days before expiry.
- Map provider token: expires every 12 months.

## Steps

1. Create the new secret in the vendor dashboard. Do not delete the old one yet.
2. Store the new value in the secrets manager under the same name with a new version.
3. Restart the checkout service so it reads the new version.
4. Place a test booking and confirm the charge succeeds.
5. Delete the old secret in the vendor dashboard.

## Reminders

The expiry dates are on the shared Platform calendar. The on-call engineer checks the calendar every Monday.
