---
type: handbook
date: 2026-03-04
tags: [on-call, operations]
---
# On-call policy

One engineer is on call each week, from Monday 09:00 to the next Monday 09:00.

## What on call means

- Acknowledge a page within 15 minutes during the day and 30 minutes at night.
- If the booking app is down for customers, open an incident channel first and fix second.
- If you cannot fix it in 30 minutes, roll back the last release with runbook RB-02: [[runbooks/rollback]].

## Escalation

Page the second engineer on the rota after 30 minutes without progress.
Priya Raman is the final escalation for the Platform team.

## After the shift

Write a short handover note. Every customer-facing outage gets an incident report within three working days.
