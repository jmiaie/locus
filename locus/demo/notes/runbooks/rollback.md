---
type: runbook
date: 2026-02-20
tags: [deploy, rollback]
---
# RB-02: Rollback runbook

How to return production to the previous release.

## Steps

1. Find the previous release tag in the release channel.
2. Run `make rollback TAG=<previous tag>`. This redeploys the previous image.
3. If the bad release ran a database migration, do not roll the schema back by hand. Page Priya Raman.
4. Confirm the error rate is back under 1 percent.

## Afterwards

Write down what you saw and link it from the incident report.
