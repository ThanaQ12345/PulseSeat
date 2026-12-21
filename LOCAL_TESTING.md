# Test PulseSeat Locally

This guide covers local setup on Windows using Python 3.15 and Docker.

## 1. Prerequisites

Install:

- Docker Desktop with Docker Compose
- Python 3.15 or newer
- Git Bash or PowerShell

The project declares `requires-python = ">=3.12"`, so Python 3.15 is supported.
The Docker API container uses Python 3.12, as defined in `Dockerfile`.

Open Git Bash in the project directory:

```bash
cd /d/Codebase/pulse
```

Verify the installed versions:

```bash
python --version
python -m pip --version
docker --version
docker compose version
```

Expected Python output:

```text
Python 3.15.0
```

Docker Desktop must be running before you continue.

## 2. Install Docker Desktop

If Docker is not installed, install Docker Desktop:

https://www.docker.com/products/docker-desktop/

During installation:

- Enable the WSL 2 backend if prompted.
- Restart Windows if prompted.

After installation, open Docker Desktop and wait until it says **Engine running**.

Verify Docker:

```bash
docker run hello-world
```

If `docker` is not recognized in PowerShell, restart PowerShell or add this directory to your `PATH`:

```text
C:\Program Files\Docker\Docker\resources\bin
```

## 3. Create a Python 3.15 Virtual Environment

From Git Bash:

```bash
cd /d/Codebase/pulse
python -m venv .venv
source .venv/Scripts/activate
```

Verify the virtual environment:

```bash
python --version
python -m pip --version
```

Upgrade pip and install the project in editable mode:

```bash
python -m pip install --upgrade pip
python -m pip install -e .
```

If dependency installation fails because a package does not support Python 3.15,
use Python 3.12 instead. Otherwise, continue with Python 3.15.

## 4. Start PulseSeat

Build and start all services:

```bash
docker compose up --build -d
```

This starts:

- PulseSeat API
- PostgreSQL 16
- Redis 7
- Prometheus
- Grafana

Check the containers:

```bash
docker compose ps
```

View API logs:

```bash
docker compose logs -f api
```

Press `Ctrl+C` to stop following the logs.

On first startup, the API creates the database tables and seeds:

- 1 theatre
- 1 screen
- 150 seats
- 2 active shows

## 5. Verify the API

Check the health endpoint:

```bash
curl http://localhost:7860/health
```

Expected response:

```json
{"status":"ok"}
```

Open these URLs:

- UI: http://localhost:7860/
- Swagger/OpenAPI: http://localhost:7860/docs
- Health: http://localhost:7860/health
- Metrics: http://localhost:7860/metrics
- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000

Grafana local login:

```text
Username: admin
Password: admin
```

## 6. Test the UI

1. Open http://localhost:7860/.
2. Select an active show.
3. Select two adjacent seats, such as `E07` and `E08`.
4. Enter a user ID.
5. Create the hold.
6. Select the `success` payment scenario.
7. Checkout.
8. Wait a few seconds.
9. Confirm that the seats become sold.

The default hold lifetime is 300 seconds.

## 7. Test the API with Git Bash

Get the first active show:

```bash
SHOW_ID=$(curl -s http://localhost:7860/api/v1/shows |
  python -c "import json,sys; print(json.load(sys.stdin)[0]['id'])")

echo "$SHOW_ID"
```

Check seat availability:

```bash
curl "http://localhost:7860/api/v1/shows/$SHOW_ID/seats"
```

Create a hold:

```bash
curl -X POST \
  "http://localhost:7860/api/v1/shows/$SHOW_ID/holds" \
  -H "Content-Type: application/json" \
  -d '{"user_id":"local-test-user","seat_labels":["E07","E08"]}'
```

Copy `hold_token` from the response and use it below:

```bash
HOLD_TOKEN="<paste-hold-token-here>"
```

Checkout the hold:

```bash
curl -i -X POST \
  "http://localhost:7860/api/v1/payments/checkout" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: local-checkout-1" \
  -d "{\"show_id\":\"$SHOW_ID\",\"user_id\":\"local-test-user\",\"hold_token\":\"$HOLD_TOKEN\",\"scenario\":\"success\"}"
```

The checkout should return HTTP `202`.

Wait for the mock payment callback:

```bash
sleep 2
```

Check the seats again:

```bash
curl "http://localhost:7860/api/v1/shows/$SHOW_ID/seats"
```

The `E07` and `E08` seats should have status `sold`.

## 8. Test a Seat Conflict

Try to hold the same seats for another user:

```bash
curl -i -X POST \
  "http://localhost:7860/api/v1/shows/$SHOW_ID/holds" \
  -H "Content-Type: application/json" \
  -d '{"user_id":"second-user","seat_labels":["E07","E08"]}'
```

If the seats are held or sold, the API should return HTTP `409 Conflict`.

## 9. Run Unit Tests

With the virtual environment active:

```bash
python -m pip install -e .
ruff check .
mypy --strict
pytest
```

The normal `pytest` run executes unit tests and skips PostgreSQL/Redis integration
tests.

The unit tests are in `tests/test_health.py`.

## 10. Run PostgreSQL/Redis Integration Tests

Start PostgreSQL and Redis:

```bash
docker compose up -d postgres redis
```

Set the integration environment variables in Git Bash:

```bash
export DATABASE_URL="postgresql+asyncpg://pulseseat:pulseseat@localhost:5432/pulseseat"
export REDIS_URL="redis://localhost:6379/0"
export PULSESEAT_INTEGRATION=1
```

Run the integration suite:

```bash
pytest tests/integration/test_concurrency_and_payments.py -q
```

These tests verify:

- 100 concurrent requests race for the same seats
- Exactly one hold succeeds
- Concurrent checkout retries create one booking
- Duplicate webhook delivery is processed once
- Late payments cannot release another customer's replacement hold

Clear the environment variables afterward:

```bash
unset DATABASE_URL
unset REDIS_URL
unset PULSESEAT_INTEGRATION
```

The integration tests are in
`tests/integration/test_concurrency_and_payments.py`.

## 11. Run a Load Test

Run a smaller local load test first:

```bash
locust -f load_tests/locustfile.py \
  --host http://localhost:7860 \
  --headless --users 20 --spawn-rate 5 --run-time 1m
```

The repository's full benchmark uses 2,000 users:

```bash
locust -f load_tests/locustfile.py \
  --host http://localhost:7860 \
  --headless --users 2000 --spawn-rate 200 --run-time 5m
```

Do not expect a free-tier or local machine to sustain 2,000 concurrent users.
Seat conflicts are expected during contention and are counted as successful
responses.

## 12. Reset the Local Environment

Remove containers and all local service volumes:

```bash
docker compose down -v
```

Start a fresh environment:

```bash
docker compose up --build -d
```

The `-v` option deletes the local PostgreSQL, Redis, Prometheus, and Grafana
data.

## 13. Stop PulseSeat

Stop the containers without deleting their data:

```bash
docker compose down
```

Deactivate the Python virtual environment:

```bash
deactivate
```

## 14. Architecture

The complete architecture, system diagram, and request-flow diagrams are in
[ARCHITECTURE.md](ARCHITECTURE.md).

## 15. GitHub and Deployment Workflow

The recommended sequence is:

1. Initialize Git locally.
2. Create a GitHub repository.
3. Commit and push the code.
4. Create Neon PostgreSQL and Upstash Redis databases.
5. Deploy the GitHub repository with Render or Hugging Face.
6. Configure secrets in the deployment service.
7. Verify `/health`, `/`, and a complete hold/checkout flow.

Do not deploy directly from your local machine as the permanent source. GitHub
should be the source of truth because deployment providers can rebuild from a
specific commit and you can reproduce deployments later.

The current workspace is not a Git repository, so initialize it before pushing:

```bash
cd /d/Codebase/pulse
git init
git branch -M main
git status
```

Create an empty repository on GitHub without adding a README, license, or
`.gitignore`. Then connect it:

```bash
git remote add origin https://github.com/<username>/<repository>.git
git add .
git commit -m "Initial PulseSeat implementation"
git push -u origin main
```

If the repository already exists on GitHub, use its actual URL in the
`git remote add` command.

After the code is on GitHub, deploy it. You cannot safely push to GitHub or
deploy a repository until you have created the GitHub repository and supplied
your GitHub credentials.
