# ADR 0001: SQLite for the mock core banking system

Status: accepted · 30 Nov 2026

## Context

Kavach needs a small system of record for the mock bank: customers, transfers, cases, holds, audit log.
The idea submission said "FastAPI + Firestore". The prototype must start with one command
(`docker compose up`), run offline for judges without a Google project, and be built in five days.

## Decision

Use SQLite through the Python standard library (`sqlite3`), one file in a Docker volume, one short
transaction per request, WAL mode.

## Consequences

- Zero extra services or credentials for local runs and tests; tests use a temp file per test.
- On Cloud Run the app runs as a single instance (`max-instances=1`) with the database on the
  instance's disk. Data resets on redeploy, which is acceptable (and convenient) for a demo.
- A real deployment would use the bank's core system through an adapter; Firestore or Cloud SQL would
  only matter for a standalone pilot. The submission deck's "Firestore" is superseded by this ADR.
