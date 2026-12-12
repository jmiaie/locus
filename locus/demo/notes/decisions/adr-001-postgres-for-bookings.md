---
type: decision
date: 2025-03-10
status: accepted
tags: [database, architecture]
---
# ADR-001: Postgres for bookings

## Context

Bookings need transactions: a bike cannot be rented to two people for the same hour. The first prototype stored bookings in a document store and we saw double bookings in testing.

## Decision

We use Postgres for all booking data. Overlapping bookings are blocked with an exclusion constraint, not with application code.

## Consequences

- One database to back up and restore.
- Reporting queries run on a read replica so they cannot slow down checkout.
- Lanternfish uses Postgres for background jobs too. See ADR-002: [[decisions/adr-002-background-jobs]].
