"""Result types for a single dealership run.

Kept deliberately small and JSON-serialisable: every run writes one of these to
disk so that "did it work?" is answered by evidence, not by a log line.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class Outcome(str, Enum):
    """How a single dealership run ended.

    The distinction between CONFIRMED and SUBMITTED_UNCONFIRMED matters: a form
    that accepts a click is not the same as a site that acknowledges a lead. We
    only ever claim the former when the page gives us positive evidence.
    """

    CONFIRMED = "confirmed"                        # submitted + site acknowledged
    SUBMITTED_UNCONFIRMED = "submitted_unconfirmed"  # submitted, no acknowledgement seen
    BLOCKED_CAPTCHA = "blocked_captcha"            # human-verification gate on the form
    BLOCKED_BOT_PROTECTION = "blocked_bot_protection"  # site refused the browser outright
    NO_INVENTORY_PAGE = "no_inventory_page"        # could not find new-vehicle listings
    NO_VEHICLE = "no_vehicle"                      # listings found, no VDP reachable
    NO_FORM = "no_form"                            # VDP reached, no inquiry form found
    FILL_FAILED = "fill_failed"                    # form found, could not complete it
    ERROR = "error"                                # unexpected failure

    @property
    def is_success(self) -> bool:
        return self is Outcome.CONFIRMED


@dataclass
class StepLog:
    """One decision the pipeline made, with the reason it made it.

    This is what makes the tool explainable after the fact -- each run's JSON
    shows which strategy found the inventory page, which vehicle was chosen and
    how each form field was matched.
    """

    step: str
    detail: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunResult:
    homepage: str
    outcome: Outcome = Outcome.ERROR
    platform: list[str] = field(default_factory=list)
    inventory_url: str | None = None
    inventory_strategy: str | None = None
    vehicle_url: str | None = None
    vehicle_title: str | None = None
    form_strategy: str | None = None
    fields_filled: dict[str, str] = field(default_factory=dict)
    confirmation_evidence: list[str] = field(default_factory=list)
    lead_post_urls: list[str] = field(default_factory=list)
    error: str | None = None
    duration_s: float = 0.0
    screenshots: list[str] = field(default_factory=list)
    steps: list[StepLog] = field(default_factory=list)

    def log(self, step: str, detail: str, **data: Any) -> None:
        self.steps.append(StepLog(step=step, detail=detail, data=data))

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["outcome"] = self.outcome.value
        return d
