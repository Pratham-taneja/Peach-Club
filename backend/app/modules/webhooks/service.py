"""What Meta's requests change (docs/M6-DESIGN.md section 5).

Every request is recorded once under a random code. Someone we can't match is recorded too, and handled by hand
(README, "Meta deletion requests").
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
from http import HTTPStatus
from typing import Literal

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.modules.social import removal
from app.modules.social.models import DeletionRequest, SocialAccount
from app.modules.social.providers.base import Platform
from app.modules.webhooks.schemas import DeletionStatus
from app.modules.webhooks.signed_request import MetaRequest

log = structlog.get_logger(__name__)

Kind = Literal["deauthorize", "deletion"]

CODE_BYTES = 16
# A request older than the last sign-in was about the access before it. Meta's clock and ours may differ a little.
CLOCK_TOLERANCE = timedelta(seconds=60)


async def handle(db: AsyncSession, kind: Kind, request: MetaRequest, *, secret_key: str) -> str:
    """Returns the confirmation code; the same one if Meta repeats the request."""
    fingerprint = f"{kind}:{request.person_id}:{int(request.issued_at.timestamp())}"
    request_hash = hmac.new(secret_key.encode(), f"meta-request:{fingerprint}".encode(), hashlib.sha256).hexdigest()
    code: str | None = await db.scalar(
        insert(DeletionRequest)
        .values(
            code=secrets.token_urlsafe(CODE_BYTES),
            kind=kind,
            platform=Platform.INSTAGRAM.value,
            request_hash=request_hash,
            person_id=request.person_id,
        )
        .on_conflict_do_nothing(index_elements=["request_hash"])
        .returning(DeletionRequest.code)
    )
    if code is None:
        known: str | None = await db.scalar(
            select(DeletionRequest.code).where(DeletionRequest.request_hash == request_hash)
        )
        if known is None:  # can't happen: requests are never deleted
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE, "Please try again.", HTTPStatus.SERVICE_UNAVAILABLE)
        return known
    await _apply(db, code, kind, request)
    await db.commit()
    return code


async def _apply(db: AsyncSession, code: str, kind: Kind, request: MetaRequest) -> None:
    where = (
        SocialAccount.platform == Platform.INSTAGRAM.value,
        SocialAccount.platform_user_id == request.person_id,
    )
    creator_id = await db.scalar(select(SocialAccount.creator_id).where(*where))
    if creator_id is None:
        log.error("meta_request_unmatched", kind=kind, confirmation=code)  # alert on this: someone has to look
        return
    await removal.lock_creator(db, creator_id)
    account = await db.scalar(select(SocialAccount).where(*where).with_for_update())
    changes = None
    if account is not None and account.connected_at <= request.issued_at + CLOCK_TOLERANCE:
        changes = _changes(kind, account)
    if account is not None and changes is not None:
        # A date already planned stays: asking twice must not make it later.
        changes["delete_after"] = func.least(SocialAccount.delete_after, changes["delete_after"])
        await db.execute(update(SocialAccount).where(SocialAccount.id == account.id).values(changes))
    log.info("meta_request", kind=kind, account_id=str(account.id) if account else None, applied=changes is not None)
    waits = changes is not None or (account is not None and account.delete_after is not None)
    await db.execute(
        update(DeletionRequest)
        .where(DeletionRequest.code == code)
        .values(
            person_id=None,
            social_account_id=account.id if account else None,
            completed_at=None if waits else func.now(),  # otherwise the purge says when it is done
        )
    )


def _changes(kind: Kind, account: SocialAccount) -> dict[str, object] | None:
    if kind == "deletion" and account.status != "revoked":
        return dict(removal.DISCONNECTED)
    if kind == "deauthorize" and account.status == "active":
        return dict(removal.WITHDRAWN)
    return None


async def deletion_status(db: AsyncSession, code: str) -> DeletionStatus:
    request = await db.get(DeletionRequest, code)
    if request is None:
        raise AppError(ErrorCode.NOT_FOUND, "Not found.", HTTPStatus.NOT_FOUND)
    done = request.completed_at
    return DeletionStatus(
        status="done" if done else "received",
        received_on=request.created_at.date(),
        done_on=done.date() if done else None,
    )
