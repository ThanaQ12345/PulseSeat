# ADR 003: Redis Pub/Sub for live seat updates

- **Status:** Accepted
- **Decision:** Publish show-scoped seat events through Redis Pub/Sub and let
  each WebSocket connection subscribe to its show's channel.

## Context

API instances can run on separate workers or hosts. Process-local WebSocket
registries would not deliver a hold or booking event to clients connected to a
different instance.

## Consequences

- All instances publish and subscribe to the same show channel, so each
  connected client receives `SEAT_HELD`, `SEAT_RELEASED`, and `SEAT_BOOKED`.
- Pub/Sub is ephemeral: clients reload the REST seat map after events and on
  hold expiry; Redis and PostgreSQL state remain the source of truth.
- There is no replay for disconnected clients. A durable event broker is not
  justified for this demo.
