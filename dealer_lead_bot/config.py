"""Run configuration and the test-lead identity.

Contact details are read from the environment (see .env.example) so that no
real email address or phone number is ever committed to the repository.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

DEFAULT_COMMENT = (
    "Hi, I'm interested in this vehicle and would like to confirm it's still "
    "available along with your best out-the-door price. Thank you."
)


@dataclass
class LeadIdentity:
    """The test customer. The name is fixed to 'Test Lead' per the assignment."""

    first_name: str = "Test"
    last_name: str = "Lead"
    email: str = ""
    phone: str = ""
    zip_code: str = "60018"          # Des Plaines, IL
    city: str = "Des Plaines"
    state: str = "IL"
    comment: str = DEFAULT_COMMENT

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    @classmethod
    def from_env(cls) -> "LeadIdentity":
        email = os.getenv("LEAD_EMAIL", "").strip()
        phone = os.getenv("LEAD_PHONE", "").strip()
        if not email or not phone:
            raise SystemExit(
                "LEAD_EMAIL and LEAD_PHONE must be set.\n"
                "Copy .env.example to .env and fill in a test mailbox and phone number."
            )
        return cls(
            email=email,
            phone=phone,
            zip_code=os.getenv("LEAD_ZIP", "60018").strip(),
            city=os.getenv("LEAD_CITY", "Des Plaines").strip(),
            state=os.getenv("LEAD_STATE", "IL").strip(),
            comment=os.getenv("LEAD_COMMENT", DEFAULT_COMMENT).strip(),
        )


@dataclass
class RunConfig:
    """Knobs for a run. Defaults are tuned for unattended batch use."""

    headless: bool = True
    # Use the locally installed Chrome build when present. This is about running
    # a real browser engine, not about disguising one -- the tool never spoofs
    # its user agent or patches fingerprinting surfaces.
    channel: str | None = "chrome"
    nav_timeout_ms: int = 45_000
    action_timeout_ms: int = 15_000
    settle_ms: int = 2_500
    # How many vehicles to try before giving up on a dealership.
    max_vehicle_attempts: int = 3
    # Submit for real, or stop just before clicking submit.
    dry_run: bool = False
    artifacts_dir: str = "artifacts"
    viewport: tuple[int, int] = (1440, 900)
