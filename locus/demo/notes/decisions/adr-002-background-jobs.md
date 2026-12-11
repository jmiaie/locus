---
type: decision
date: 2025-06-02
status: accepted
tags: [architecture, jobs]
---
# ADR-002: Background jobs in Postgres

## Context

Receipts, reminder emails and refunds run in the background. We had a separate queue server that nobody on the team knew well, and it lost jobs twice during restarts.

## Decision

Jobs are rows in a Postgres table, claimed with `SELECT ... FOR UPDATE SKIP LOCKED`. The job table replaced the queue server in June 2025.

## Consequences

- A job and the booking it belongs to commit in the same transaction.
- Throughput is lower than a dedicated queue. At about 40 jobs per second we are far below the limit we measured in testing.
- If volume grows by ten times we will revisit this decision.
