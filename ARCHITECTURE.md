# PulseSeat Architecture

PulseSeat is an asynchronous theatre-seat booking engine designed to demonstrate
how to make high-contention operations safe without sacrificing responsiveness.

The architecture separates:

- **Fast, atomic seat ownership** — Redis + Lua
- **Durable booking truth** — PostgreSQL
- **Reliable payment transitions** — signed, deduplicated webhooks
- **Real-time user feedback** — Redis Pub/Sub + WebSockets

## 1. Architecture at a Glance

```mermaid
flowchart LR
    User[Customer Browser]

    subgraph Edge["Presentation"]
        UI[Zero-build Web UI]
        WS[WebSocket Client]
    end

    subgraph App["PulseSeat Application"]
        API[FastAPI Async API]
        Hold[Seat Hold Service]
        Booking[Booking and Payment Service]
        Pricing[Pricing Engine]
        PubSub[Redis Pub/Sub Adapter]
    end

    subgraph Data["Durable and Ephemeral State"]
        PG[(PostgreSQL 16)]
        Redis[(Redis 7)]
    end

    subgraph Ops["Observability"]
        Metrics[Prometheus Metrics]
        Grafana[Grafana Dashboard]
    end

    User --> UI
    User --> WS
    UI -->|HTTP REST| API
    WS <-->|WebSocket| API

    API --> Hold
    API --> Booking
    API --> Pricing
    API --> PubSub

    Hold -->|Atomic Lua scripts| Redis
    Booking -->|Async SQL| PG
    Booking -->|Hold validation| Redis
    PubSub -->|Publish and subscribe| Redis

    API -->|/metrics| Metrics
    Metrics --> Grafana
```

### Architectural principles

| Principle | Implementation |
| --- | --- |
| Atomic contention handling | Redis Lua scripts acquire or release all requested seats in one operation. |
| Durable source of truth | PostgreSQL stores bookings, booking seats, idempotency records, and processed webhook events. |
| Idempotent payment processing | Checkout keys and webhook event IDs are persisted as unique database records. |
| Final double-booking guard | PostgreSQL's unique `(show_id, seat_label)` constraint prevents duplicate sold seats. |
| Real-time feedback | Redis Pub/Sub broadcasts seat events to WebSocket clients. |
| Stateless API instances | Seat ownership and hold metadata live in Redis; durable state lives in PostgreSQL. |
| Observable behavior | FastAPI metrics are exposed to Prometheus and visualized in Grafana. |

## 2. Request and Data Flow

### 2.1 Seat hold flow

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI API
    participant DB as PostgreSQL
    participant Redis
    participant WS as WebSocket Clients

    Browser->>API: POST /api/v1/shows/{show_id}/holds
    API->>DB: Read show layout and sold seats
    DB-->>API: Show, seat tiers, sold seat labels
    API->>API: Validate labels and calculate price snapshot
    API->>Redis: Eval atomic Lua hold script

    alt Every seat is available
        Redis-->>API: Hold token and expiry
        Redis-->>WS: Publish SEAT_HELD
        API-->>Browser: 201 + hold token + frozen prices
    else One or more seats are unavailable
        Redis-->>API: Conflicting seat
        API-->>Browser: 409 Conflict
    end
```

The hold operation is intentionally two-phase:

1. PostgreSQL identifies the show layout and seats already sold.
2. Redis atomically checks and acquires every requested seat with a Lua script.

If any seat is unavailable, the complete request fails. The application never
partially holds a multi-seat request.

### 2.2 Checkout and webhook flow

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI API
    participant DB as PostgreSQL
    participant Redis
    participant Mock as Mock Payment Gateway

    Browser->>API: POST checkout + Idempotency-Key
    API->>Redis: Validate hold token and ownership
    Redis-->>API: Hold metadata and seat snapshots

    API->>DB: Insert idempotency record and PENDING booking
    DB-->>API: Commit success
    API-->>Browser: 202 Accepted

    API->>Mock: Schedule signed payment callback
    Mock->>API: POST signed payment webhook
    API->>API: Verify HMAC-SHA256 signature
    API->>DB: Insert processed event ID

    alt Event is new
        API->>DB: Lock booking and commit outcome
        API->>DB: Insert booking seats
        DB-->>API: Confirmed or refund-required
        API->>Redis: Release hold and publish seat event
        API-->>Mock: 200 with booking state
    else Event was already processed
        DB-->>API: Duplicate event
        API-->>Mock: 200 duplicate
    end
```

The checkout endpoint returns `202 Accepted` before the mock payment callback
completes. This models asynchronous payment processing while keeping the local
demo dependency-free.

## 3. Consistency and Concurrency Model

```mermaid
flowchart TB
    Request[Concurrent Seat Requests]
    RedisCheck{Redis Lua Atomic Check}
    OneWinner[One Request Wins]
    Others[Other Requests Receive 409]
    DBCheck{PostgreSQL Unique Constraint}
    Confirm[Booking Confirmed]
    Refund[Refund Initiated]

    Request --> RedisCheck
    RedisCheck -->|All seats acquired| OneWinner
    RedisCheck -->|Seat already owned| Others
    OneWinner --> DBCheck
    DBCheck -->|No sold-seat conflict| Confirm
    DBCheck -->|Constraint conflict| Refund
```

PulseSeat uses defense in depth:

| Layer | Guarantee |
| --- | --- |
| Redis Lua | Atomic multi-seat acquisition for active holds |
| Hold TTL | Prevents abandoned holds from remaining forever |
| Idempotency record | Prevents duplicate checkout creation for the same key |
| Processed webhook record | Ensures an event is applied once |
| Database transaction | Commits booking state and booking seats together |
| Unique database constraint | Prevents duplicate sold seats if a race reaches PostgreSQL |

For a late successful payment, the hold may no longer exist. The booking is then
marked `REFUND_INITIATED` instead of releasing another customer's replacement
hold.

## 4. State Model

```mermaid
stateDiagram-v2
    [*] --> PENDING: Checkout creates booking
    PENDING --> CONFIRMED: Successful webhook + valid hold
    PENDING --> FAILED: Failed webhook + active hold
    PENDING --> EXPIRED: Failed webhook + expired hold
    PENDING --> REFUND_INITIATED: Successful webhook + expired hold
    PENDING --> REFUND_INITIATED: Seat constraint conflict
    CONFIRMED --> [*]
    FAILED --> [*]
    EXPIRED --> [*]
    REFUND_INITIATED --> [*]
```

The booking state and booking-seat rows are committed in the same PostgreSQL
transaction. This prevents a confirmed booking from existing without its seats,
or seats from existing without a valid booking state.

## 5. Component Responsibilities

| Component | Responsibility |
| --- | --- |
| `app/main.py` | Creates the FastAPI application, lifespan, metrics, static UI, and health endpoint. |
| `app/api/v1/` | Exposes show discovery, seat availability, hold, checkout, webhook, and admin APIs. |
| `app/api/websockets.py` | Connects browser clients to Redis Pub/Sub seat events. |
| `app/services/seat_lock.py` | Creates, validates, and releases Redis-backed holds. |
| `app/core/lua/` | Executes atomic Redis operations for multi-seat holds and releases. |
| `app/services/booking.py` | Implements idempotency, booking transitions, and webhook deduplication. |
| `app/services/payment.py` | Signs mock callbacks and verifies HMAC-SHA256 webhook signatures. |
| `app/services/pricing.py` | Applies tier pricing and occupancy-based surge pricing. |
| `app/core/database.py` | Creates the async PostgreSQL engine and session factory. |
| `app/core/seed.py` | Creates deterministic demo theatre, screen, seat, and show data. |
| `app/models/` | Defines durable database tables and booking states. |
| `static/index.html` | Provides the no-build browser interface. |

## 6. Real-Time Seat Updates

```mermaid
flowchart LR
    API[FastAPI API] -->|PUBLISH| Redis[(Redis Pub/Sub)]
    Redis -->|SEAT_HELD| WS1[WebSocket Client]
    Redis -->|SEAT_BOOKED| WS2[WebSocket Client]
    Redis -->|SEAT_RELEASED| WS3[WebSocket Client]
    Browser[Browser] -->|GET /seats| API
```

The browser receives immediate event notifications through:

```text
/ws/shows/{show_id}
```

The event stream is an optimization for user experience. The API's seat endpoint
remains the authoritative read path for current availability.

## 7. Deployment Architecture

### Local Docker topology

```mermaid
flowchart TB
    Host[Windows Host]

    Host -->|localhost:7860| API[PulseSeat API]
    Host -->|localhost:5432| PG[(PostgreSQL 16)]
    Host -->|localhost:6379| Redis[(Redis 7)]
    Host -->|localhost:9090| Prometheus[Prometheus]
    Host -->|localhost:3000| Grafana[Grafana]

    API --> PG
    API --> Redis
    Prometheus -->|Scrape /metrics| API
    Grafana --> Prometheus
```

The API container uses Python 3.12. The host's Python 3.15 environment can run
the editable installation, linting, type checking, and tests.

### Production-style cloud topology

```mermaid
flowchart LR
    Browser[Browser]
    GitHub[GitHub Repository]
    Web[Render or Hugging Face\nDocker Web Service]
    Neon[(Neon PostgreSQL)]
    Upstash[(Upstash Redis)]

    GitHub -->|Build from commit| Web
    Browser -->|HTTPS| Web
    Web -->|TLS PostgreSQL| Neon
    Web -->|TLS Redis| Upstash
```

The deployment provider builds the repository's `Dockerfile`, injects runtime
secrets, and supplies the `PORT` variable. GitHub remains the source of truth.

## 8. Security and Operational Boundaries

| Concern | Control |
| --- | --- |
| Webhook authenticity | HMAC-SHA256 signature validation |
| Production secrets | Private `PAYMENT_WEBHOOK_SECRET` and deployment-managed environment variables |
| Database transport | `sslmode=require` or `DATABASE_SSL=true` |
| Redis transport | `rediss://` for TLS-enabled Upstash |
| Admin controls | `ADMIN_TOKEN` required by the chaos endpoint |
| Local credentials | Never reuse local PostgreSQL credentials outside development |
| Repository hygiene | `.gitignore` excludes virtual environments, caches, `.env`, and local secrets |

## 9. Scalability and Failure Behavior

### Scaling the API

The API is stateless at the application level. Additional API instances can
share the same PostgreSQL and Redis services. Redis coordinates seat ownership,
while PostgreSQL preserves durable booking truth.

### Failure scenarios

| Failure | Expected behavior |
| --- | --- |
| Redis unavailable | Seat hold operations fail explicitly; no partial booking is created. |
| PostgreSQL unavailable | Checkout or database-backed reads fail; the API does not fabricate success. |
| Payment callback delayed | Booking remains `PENDING` until a valid webhook arrives. |
| Duplicate webhook | Event is deduplicated and returns a duplicate response. |
| Hold expired before payment | Successful payment becomes `REFUND_INITIATED`. |
| Another customer replaces expired hold | Late payment does not release the replacement hold. |
| Database seat conflict | Booking is rolled back and transitioned to `REFUND_INITIATED`. |

This design favors explicit failure and durable consistency over silent
success-shaped fallbacks.

## 10. Testing Strategy

```mermaid
flowchart LR
    Unit[Unit Tests] --> Ruff[Ruff Lint]
    Unit --> Mypy[Mypy Strict]
    Integration[PostgreSQL + Redis Integration Tests] --> Unit
    Load[Locust Load Test] --> Integration
    Load --> Observe[Prometheus and Grafana]
```

The test layers verify different guarantees:

- **Unit tests** validate URL normalization, pricing, seed dimensions, signatures,
  route registration, and health behavior.
- **Integration tests** validate concurrent seat races, checkout idempotency,
  webhook deduplication, and late-payment safety.
- **Load tests** exercise high-contention seat holds and successful checkouts.
- **Observability** exposes request metrics for performance investigation.

See [LOCAL_TESTING.md](LOCAL_TESTING.md) for setup and execution steps.
