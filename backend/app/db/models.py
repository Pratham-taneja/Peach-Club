"""Import every ORM model so ``Base.metadata`` is complete (Alembic autogenerate and the model/migration test).

Add new model modules here.
"""

from __future__ import annotations

from app.core.flags import FeatureFlag
from app.db.base import Base
from app.modules.auth.models import CreatorTwoFactor
from app.modules.creators.models import Creator
from app.modules.social.models import (
    AudienceDemographic,
    DeletionRequest,
    MetricSnapshot,
    ProviderQuotaUsage,
    SocialAccount,
)

__all__ = [
    "AudienceDemographic",
    "Base",
    "Creator",
    "CreatorTwoFactor",
    "DeletionRequest",
    "FeatureFlag",
    "MetricSnapshot",
    "ProviderQuotaUsage",
    "SocialAccount",
]
