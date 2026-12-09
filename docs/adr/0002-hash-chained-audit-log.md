# ADR 0002: Hash-chained, append-only audit log in the review database

Status: accepted

## Context
Compliance reviewers need to show who accepted or rejected each finding, what the model proposed, what the
guardrails removed, which questions were asked and refused, and when data left the system (exports). The log has
to make later edits visible.

## Options
1. Plain audit table. Simple, but an edited row is indistinguishable from an original.
2. External append-only store (WORM bucket, ledger DB). Strong, but adds infrastructure to a small tool.
3. **Hash chain inside the same database** (chosen): each row stores `prev_hash` and
   `hash = sha256(prev_hash || canonical_json(seq, ts, actor, action, contract_id, finding_id, payload))`.

## Decision
Option 3, with `GET /api/audit/verify` and `clausereview audit verify` recomputing the chain. Canonical JSON uses
sorted keys and fixed separators so SQLite and PostgreSQL produce the same hashes.

## Consequences
- Editing or deleting any event breaks verification at that row (tests: tamper and delete cases, on SQLite and
  PostgreSQL; 40 concurrent decisions keep a single valid chain on PostgreSQL).
- Tamper-evident, not tamper-proof: an attacker who can rewrite every row can rebuild the chain. Anchoring the head
  hash externally (signed, or published daily) is the documented next step.
- Appends are serialised by a process-level lock: one app process per database.
