# ADR 002: Idempotent checkout and webhook settlement

- **Status:** Accepted
- **Decision:** Persist checkout idempotency keys and processed webhook event IDs
  in PostgreSQL. Finalize booking state and insert booking seats in one
  transaction; refund paid events that cannot safely claim their seats.

## Context

Clients retry requests after timeouts, and payment gateways retry callbacks.
Either retry must not create another booking or confirm a second seat claim.

## Consequences

- A repeated checkout key and matching request hash returns the stored response;
  reusing that key for a different request returns a conflict.
- `ProcessedWebhook.event_id` is the event deduplication key and is inserted in
  the same transaction as the booking transition.
- Confirmed booking state and its `BookingSeat` rows commit atomically.
- A success arriving after its hold has expired transitions to
  `REFUND_INITIATED`; a database uniqueness conflict also rolls back seat
  assignment before recording the refund state.
- The mock gateway demonstrates this contract; a production gateway requires
  its own reconciliation and refund execution integration.
