---
type: runbook
date: 2025-11-05
tags: [database, backup]
---
# RB-04: Restoring the bookings database

Backups run every night at 02:00 UTC and are kept for 30 days.

## When to restore

Only restore when data was lost or damaged. For a bad release, roll back the release instead.

## Steps

1. Stop the booking API so no new writes arrive.
2. Pick the backup from the night before the damage.
3. Run `make restore BACKUP=<date>` against a new database instance.
4. Compare booking counts for the last seven days with the reporting copy.
5. Point the API at the restored instance and start it.

A full restore takes about 40 minutes for the current database size.
