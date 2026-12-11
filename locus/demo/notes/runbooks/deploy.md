---
type: runbook
date: 2026-02-20
tags: [deploy, release]
---
# RB-01: Deploy runbook

How to ship the booking app to production.

## Before you deploy

- The main branch must have a green CI run.
- Do not deploy after 16:00 on a Friday unless you are fixing an outage.
- Tell the on-call engineer in the release channel.

## Deploy

1. Tag the commit: `git tag release-YYYY-MM-DD-N`.
2. Push the tag. The pipeline builds the image and runs database migrations.
3. Watch the error rate dashboard for 15 minutes.

## If something looks wrong

Error rate above 2 percent for five minutes means roll back. Follow runbook RB-02: [[runbooks/rollback]].
