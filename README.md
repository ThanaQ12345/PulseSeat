# PulseSeat
PulseSeat is an open-source theatre seat booking engine built with FastAPI,
SQLAlchemy 2.0 async, PostgreSQL 16, and Redis 7. It demonstrates atomic
multi-seat holds, idempotent payment handling, dynamic pricing, and real-time
seat updates without paid third-party APIs.

## Features

- Redis Lua holds acquire all requested seats atomically and expire after 300
  seconds. PostgreSQL's unique `(show_id, seat_label)` constraint is the final
  guard against double booking.
- Seat-tier pricing is frozen at hold creation; a 15% surge applies when show
  occupancy is greater than 80%.
- Checkout requires `Idempotency-Key`. Signed HMAC-SHA256 webhooks are
  deduplicated by event ID and commit booking state and seat rows together.
- Late successful payments after a hold expires transition to
  `REFUND_INITIATED`; the mock gateway has success, failure, duplicate, and late
  scenarios.
- The live cinema map is a zero-build HTML/CSS/JavaScript page at `/`.
  WebSockets at `/ws/shows/{show_id}` receive Redis Pub/Sub seat events.
- Prometheus metrics are at `/metrics`; Grafana and Prometheus are included in
  local Compose.

## Local setup

Requirements: Docker Desktop with Compose. The API, PostgreSQL, Redis,
Prometheus, and Grafana start together:

```sh
docker compose up --build
```

Open:

- UI: `http://localhost:7860/`
- OpenAPI: `http://localhost:7860/docs`
- Health: `http://localhost:7860/health`
- Metrics: `http://localhost:7860/metrics`
- Prometheus: `http://localhost:9090`
- Grafana: `http://localhost:3000` (local demo login: `admin` / `admin`)

Stop the local stack with `docker compose down`. Add `-v` to remove local database,
Redis, Prometheus, and Grafana volumes and reset demo data:

```sh
docker compose down -v
```

On first startup the API creates missing model tables and seeds one theatre,
one screen with 150 tiered seats, and two active shows. The seed operation is
idempotent. Local Compose uses `pulseseat` / `pulseseat` database credentials;
do not reuse them outside local development.

### Environment

| Variable | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` | PostgreSQL connection URL | local Compose URL |
| `DATABASE_SSL` | Require PostgreSQL TLS | `false` |
| `REDIS_URL` | Redis connection URL | `redis://localhost:6379/0` |
| `SEAT_HOLD_TTL_SECONDS` | Hold lifetime | `300` |
| `PAYMENT_WEBHOOK_SECRET` | HMAC secret for mock callbacks | local-only development secret |
| `PAYMENT_WEBHOOK_DELAY_SECONDS` | Mock gateway delay | `1` |
| `PAYMENT_SCENARIO` | Default mock outcome | `success` |
| `ADMIN_TOKEN` | Enables `/api/v1/admin/chaos` when set | disabled |
| `PORT` | HTTP bind port (Render / Spaces) | `7860` |

`postgres://` and `postgresql://` URLs are normalized to the asyncpg driver.
Neon hostnames use TLS automatically; `sslmode=require` is translated for
asyncpg. Upstash connections should use `rediss://` for TLS. Configure a
private `PAYMENT_WEBHOOK_SECRET` before deploying. The chaos endpoint requires
that `ADMIN_TOKEN` be sent in `X-Admin-Token`.

## API walkthrough

1. `GET /api/v1/shows` discovers active show IDs.
2. `GET /api/v1/shows/{show_id}/seats` returns sold, held, and available seats.
3. `POST /api/v1/shows/{show_id}/holds` with `user_id` and `seat_labels` creates
   an atomic hold and price snapshot.
4. `POST /api/v1/payments/checkout` with the hold token and `Idempotency-Key`
   creates a pending booking and schedules a mock callback. An optional
   `scenario` selects `success`, `fail`, `duplicate_webhook`, or
   `late_after_expiry`.
5. `POST /api/v1/webhooks/payment` accepts only a valid
   `X-Webhook-Signature`. The mock gateway signs and dispatches the same
   contract internally.

### Seat hold and live update sequence

```mermaid
sequenceDiagram
    participant Browser
    participant API as FastAPI
    participant Redis
    participant WS as Connected WebSockets
    participant DB as PostgreSQL
    Browser->>API: POST /shows/{id}/holds
    API->>DB: Read show, layout, and sold seats
    API->>Redis: Lua: check + set all seat locks (300s)
    Redis-->>WS: Publish SEAT_HELD
    Redis-->>API: Hold token + expiry
    API-->>Browser: 201 + price snapshot
    WS-->>Browser: Broadcast seat update
    Browser->>API: GET /shows/{id}/seats after event / expiry
```

### Idempotent payment and webhook sequence

```mermaid
sequenceDiagram
    participant Browser
    participant API as FastAPI
    participant Redis
    participant DB as PostgreSQL
    participant Gateway as Mock Gateway
    Browser->>API: POST checkout + Idempotency-Key
    API->>Redis: Verify hold and frozen price
    API->>DB: Store idempotency response + PENDING booking
    API-->>Browser: 202 Accepted
    API->>Gateway: Schedule mock outcome
    Gateway->>API: Signed payment webhook
    API->>DB: Insert event ID + lock booking
    API->>DB: Confirm + insert seats (one transaction)
    Note over API,DB: Expired hold or seat conflict => REFUND_INITIATED
    API->>Redis: Release hold + publish SEAT_BOOKED / SEAT_RELEASED
```

## Tests and load testing

Install the project and run static checks/unit tests:

```sh
python -m pip install -e .
ruff check .
mypy --strict
pytest
```

PostgreSQL/Redis race tests are in
[`tests/integration/test_concurrency_and_payments.py`](./tests/integration/test_concurrency_and_payments.py).
CI sets `PULSESEAT_INTEGRATION=1` and runs them against PostgreSQL 16 and Redis
7 service containers. To run them locally, start the services and configure
the same connection variables:

```sh
docker compose up -d postgres redis
# Bash:
export DATABASE_URL=postgresql+asyncpg://pulseseat:pulseseat@localhost:5432/pulseseat
export REDIS_URL=redis://localhost:6379/0
export PULSESEAT_INTEGRATION=1
pytest tests/integration/test_concurrency_and_payments.py -q
```

The integration suite races 100 clients for the same two seats (one success,
99 conflicts), retries the same checkout key concurrently, deduplicates
concurrent webhook deliveries, and verifies that a late payment cannot release
another customer's replacement hold.

The Locust scenario in [`load_tests/locustfile.py`](./load_tests/locustfile.py)
discovers a show once per simulated user, then repeatedly rushes randomly
selected adjacent seat pairs and checks out successful holds. Run a 2,000-user
test against a suitably provisioned deployment:

```sh
locust -f load_tests/locustfile.py --host http://localhost:7860 \
  --headless --users 2000 --spawn-rate 200 --run-time 5m
```

Seat conflicts are expected contention and are counted as successful load-test
responses; other unexpected statuses remain failures. A free-tier instance may
not sustain 2,000 concurrent clients—use this as a benchmark, not a capacity
claim.

## Demo boundaries

PulseSeat is designed for local and educational use. Before treating it as a
production template, account for these limitations:

- Mock payments are dispatched from FastAPI background tasks; they are not
  durable or retried by an external job queue.
- Chaos settings are stored in process memory and are not shared across API
  instances.
- Database tables are created with SQLAlchemy `create_all`; use an Alembic or
  equivalent migration workflow for production schema changes.
- The demo does not provide customer authentication or authorization. Protect
  new production endpoints and use a private `PAYMENT_WEBHOOK_SECRET`.
- Redis and PostgreSQL remain separate sources of truth: Redis owns temporary
  holds, while PostgreSQL owns confirmed bookings and the final
  `(show_id, seat_label)` uniqueness constraint.
- Grafana and local service credentials in Compose are development-only values.
  Replace database passwords, Grafana credentials, and the webhook and admin
  secrets before deploying.

## Free cloud deployment

Free plan availability and limits change by provider; confirm current quotas.
Free web services may sleep, have limited CPU/RAM, and are not an SLA.

1. Push the repository to GitHub.
2. Create a free PostgreSQL database on Neon and a free Redis database on
   Upstash.
3. Create a Docker Web Service on Render **or** a Docker Space on Hugging Face.
   The provided Dockerfile binds to the platform's `PORT` (default `7860`).
4. Set deployment secrets/environment variables:

   ```text
   DATABASE_URL=postgresql://<user>:<password>@<neon-host>/<database>?sslmode=require
   REDIS_URL=rediss://default:<upstash-token>@<upstash-host>:6379
   PAYMENT_WEBHOOK_SECRET=<private-random-secret>
   ```

   Neon TLS is enabled by its `sslmode=require` URL; alternatively set
   `DATABASE_SSL=true`. `rediss://` enables Upstash TLS. Set `ADMIN_TOKEN` only
   if you need the chaos controls, and keep it private.

5. Deploy. The app creates its demo schema and seed data at startup. Verify
   `/health`, then open `/` to test holds and simulated payments.

No paid API is required: payment handling is a mock flow, and the database,
Redis, and hosting options have free tiers subject to each provider's current
limits.

## Architecture decisions

- [PulseSeat architecture overview](./ARCHITECTURE.md)
- [ADR 001: Redis Lua locks vs database locks](./docs/adr/001-redis-lua-vs-db-locks.md)
- [ADR 002: Idempotent webhooks and auto-refunds](./docs/adr/002-idempotent-webhooks-and-auto-refunds.md)
- [ADR 003: Pub/Sub seat updates](./docs/adr/003-pub-sub-seat-updates.md)
