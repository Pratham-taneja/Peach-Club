"""Requests from Meta. Public, so nothing is trusted before the signature has been checked."""

from __future__ import annotations

from http import HTTPStatus
from typing import Annotated
from urllib.parse import parse_qs, urlencode

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode, error_responses
from app.core.rate_limit import client_ip_key, get_rate_limiter, rate_limit_dependency
from app.db.session import get_session
from app.modules.webhooks import service
from app.modules.webhooks.schemas import DeauthorizeAnswer, DeletionAnswer, DeletionStatus
from app.modules.webhooks.signed_request import BadSignatureError, MetaRequest, read_signed_request

router = APIRouter(prefix="/webhooks/meta", tags=["webhooks"])

MAX_BODY_BYTES = 8 * 1024
BAD_SIGNATURES_PER_MINUTE = 30  # per address; Meta's own requests never count
STATUS_LIMIT = 30

Db = Annotated[AsyncSession, Depends(get_session)]

_FORM = {
    "requestBody": {
        "required": True,
        "content": {
            "application/x-www-form-urlencoded": {
                "schema": {
                    "type": "object",
                    "required": ["signed_request"],
                    "properties": {"signed_request": {"type": "string"}},
                }
            }
        },
    }
}


async def _signed(request: Request) -> MetaRequest:
    secret = request.app.state.settings.ig_app_secret
    if secret is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE, "Not available.", HTTPStatus.SERVICE_UNAVAILABLE)
    form = parse_qs((await _body(request)).decode("ascii", errors="replace"))
    try:
        return read_signed_request(form.get("signed_request", [""])[0], secret.get_secret_value())
    except BadSignatureError:
        tries = await get_rate_limiter(request).hit(
            "meta_bad_signature", client_ip_key(request), limit=BAD_SIGNATURES_PER_MINUTE, window_seconds=60
        )
        if not tries.allowed:
            raise AppError(
                ErrorCode.RATE_LIMITED,
                "Too many requests. Please slow down.",
                HTTPStatus.TOO_MANY_REQUESTS,
                headers={"Retry-After": str(tries.retry_after)},
            ) from None
        raise AppError(ErrorCode.INVALID_SIGNATURE, "Invalid signature.") from None


async def _body(request: Request) -> bytes:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Too large.", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
    return body


SignedByMeta = Annotated[MetaRequest, Depends(_signed)]


async def _handle(request: Request, db: AsyncSession, kind: service.Kind, signed: MetaRequest) -> str:
    return await service.handle(db, kind, signed, secret_key=request.app.state.settings.secret_key.get_secret_value())


@router.post(
    "/deauthorize",
    summary="Meta: someone removed PeachClub",
    description="Our access ends at once. What we collected is erased within 7 days, unless the creator reconnects.",
    response_model=DeauthorizeAnswer,
    responses=error_responses(400, 413, 429, 500, 503),
    openapi_extra=_FORM,
)
async def deauthorize(request: Request, signed: SignedByMeta, db: Db) -> DeauthorizeAnswer:
    await _handle(request, db, "deauthorize", signed)
    return DeauthorizeAnswer()


@router.post(
    "/data-deletion",
    summary="Meta: someone wants their data deleted",
    response_model=DeletionAnswer,
    responses=error_responses(400, 413, 429, 500, 503),
    openapi_extra=_FORM,
)
async def data_deletion(request: Request, signed: SignedByMeta, db: Db) -> DeletionAnswer:
    code = await _handle(request, db, "deletion", signed)
    site = request.app.state.settings.frontend_url.rstrip("/")
    return DeletionAnswer(url=f"{site}/data-deletion.html?{urlencode({'code': code})}", confirmation_code=code)


@router.get(
    "/deletion-status/{code}",
    summary="How far a data deletion is",
    description="Says nothing about whose data it was.",
    response_model=DeletionStatus,
    responses=error_responses(404, 422, 429, 500, 503),
    dependencies=[Depends(rate_limit_dependency("deletion_status", limit=STATUS_LIMIT, window_seconds=60))],
)
async def get_deletion_status(code: Annotated[str, Path(max_length=100)], db: Db) -> DeletionStatus:
    return await service.deletion_status(db, code)
