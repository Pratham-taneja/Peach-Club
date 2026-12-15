"""Liveness and readiness probes for the load balancer and orchestrator."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.core.health import ReadinessRegistry
from app.modules.health.schemas import Liveness, Readiness

router = APIRouter(prefix="/health", tags=["health"])


@router.get("", summary="Liveness: the process is up", response_model=Liveness)
async def liveness() -> Liveness:
    return Liveness()


@router.get(
    "/ready",
    summary="Readiness: dependencies are reachable",
    response_model=Readiness,
    responses={503: {"model": Readiness, "description": "A dependency is unavailable"}},
)
async def readiness(request: Request, response: Response) -> Readiness:
    registry: ReadinessRegistry = request.app.state.readiness
    checks = await registry.run()
    healthy = all(checks.values())
    if not healthy:
        response.status_code = 503
    return Readiness(status="ok" if healthy else "unavailable", checks=checks)
