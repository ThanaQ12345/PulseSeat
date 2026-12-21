"""Locust workload for a high-contention showtime seat rush."""

import random
from string import ascii_uppercase
from uuid import uuid4

from locust import HttpUser, between, task


class SeatRushUser(HttpUser):
    """Reserve random adjacent seat pairs and check out successful holds."""

    wait_time = between(0.1, 0.8)

    def on_start(self) -> None:
        self.user_id = f"locust_{uuid4().hex[:16]}"
        self.show_ids: list[str] = []
        with self.client.get(
            "/api/v1/shows",
            name="GET /api/v1/shows",
            catch_response=True,
        ) as response:
            if response.status_code != 200:
                response.failure(f"Show discovery returned {response.status_code}")
                self.stop()
                return
            shows = response.json()
            self.show_ids = [str(show["id"]) for show in shows]
            if not self.show_ids:
                response.failure("No active shows were returned")
                self.stop()
                return
            response.success()

    @task
    def rush_showtime(self) -> None:
        show_id = random.choice(self.show_ids)
        row = random.choice(ascii_uppercase[:10])
        first_seat = random.randint(1, 14)
        seat_labels = [f"{row}{first_seat:02d}", f"{row}{first_seat + 1:02d}"]
        hold_token: str | None = None

        with self.client.post(
            f"/api/v1/shows/{show_id}/holds",
            json={"user_id": self.user_id, "seat_labels": seat_labels},
            name="POST /api/v1/shows/:id/holds",
            catch_response=True,
        ) as response:
            if response.status_code == 201:
                hold_token = str(response.json()["hold_token"])
                response.success()
            elif response.status_code == 409:
                response.success()
            else:
                response.failure(f"Seat hold returned {response.status_code}")

        if hold_token is None:
            return

        with self.client.post(
            "/api/v1/payments/checkout",
            json={
                "show_id": show_id,
                "user_id": self.user_id,
                "hold_token": hold_token,
                "scenario": "success",
            },
            headers={"Idempotency-Key": str(uuid4())},
            name="POST /api/v1/payments/checkout",
            catch_response=True,
        ) as response:
            if response.status_code == 202:
                response.success()
            else:
                response.failure(f"Checkout returned {response.status_code}")
