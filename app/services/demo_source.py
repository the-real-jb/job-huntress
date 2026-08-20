"""Idempotent setup for the offline recruiter-console demo source."""

from datetime import datetime

from app.sources.demo import DEMO_SOURCE_ID
from app.tracker.recruiter_models import SourceDefinition, SourceSubscription
from app.tracker.uow import UnitOfWorkFactory

DEMO_SUBSCRIPTION_ID = "demo-default"


def ensure_demo_source(uow_factory: UnitOfWorkFactory, *, now: datetime) -> str:
    """Ensure the local demo source and its single subscription exist exactly once."""
    with uow_factory() as uow:
        if uow.sources.get_definition(DEMO_SOURCE_ID) is None:
            uow.sources.add_definition(SourceDefinition(
                id=DEMO_SOURCE_ID,
                adapter_kind="demo",
                adapter_version="1.0.0",
                config_schema_version="1",
                display_name="Offline Demo",
                credibility_tier="official_board",
                access_method="demo",
                enabled=True,
                retained_fields=[],
                policy_reviewed_at=now,
            ))
        if uow.sources.get_subscription(DEMO_SUBSCRIPTION_ID) is None:
            uow.sources.add_subscription(SourceSubscription(
                id=DEMO_SUBSCRIPTION_ID,
                source_definition_id=DEMO_SOURCE_ID,
                name="Offline A/B/D demo",
                enabled=True,
            ))
        uow.commit()
    return DEMO_SUBSCRIPTION_ID
