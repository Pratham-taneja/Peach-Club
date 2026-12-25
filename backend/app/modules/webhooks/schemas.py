from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class DeauthorizeAnswer(BaseModel):
    """Meta only looks at the status code."""


class DeletionAnswer(BaseModel):
    """The two fields Meta shows to the person who asked."""

    url: str = Field(description="Page where the person can see how far the deletion is.")
    confirmation_code: str


class DeletionStatus(BaseModel):
    status: Literal["received", "done"]
    received_on: date
    done_on: date | None
