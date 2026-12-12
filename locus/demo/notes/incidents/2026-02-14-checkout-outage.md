---
type: incident
date: 2026-02-14
severity: high
tags: [incident, checkout, payments]
---
# INC-07: Checkout outage on 14 February 2026

## Summary

Customers could not pay for bookings for 52 minutes on Saturday 14 February, from 09:08 to 10:00 UTC. Browsing and existing bookings were not affected.

## What happened

Every charge request was rejected by the payment provider with an authentication error. The checkout service was healthy and no release had gone out that week, so a rollback would not have helped.

## Root cause

The payment provider secret had expired that morning. Nobody had renewed it because the reminder lived in one person's private calendar.

## Fix

The on-call engineer followed runbook RB-03 and payments recovered at 10:00 UTC.

## Follow-up

- Expiry dates moved to the shared Platform calendar.
- An alert now fires 14 days before any vendor credential expires.
- 37 customers who failed to pay were emailed a discount code.
