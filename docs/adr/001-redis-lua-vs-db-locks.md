# ADR 001: Redis Lua locks instead of database seat locks

- **Status:** Accepted
- **Decision:** Acquire and release every requested seat in one Redis Lua script,
  using a 300-second expiry; retain PostgreSQL's unique constraint as the final
  booking invariant.

## Context

Seat selection is a high-contention, short-lived operation. Database row locks
would hold connections and transactions open while customers decide whether to
pay, and a multi-seat request must not partially succeed.

## Consequences

- Redis performs the all-or-nothing hold check and sets all seat keys with one
  TTL; competing requests receive a conflict without a database write.
- Lua publishes the corresponding seat event in the same Redis operation.
- PostgreSQL remains authoritative for completed bookings through
  `UNIQUE(show_id, seat_label)`, protecting against races and stale Redis state.
- Redis holds are temporary coordination state, not durable purchase records.
