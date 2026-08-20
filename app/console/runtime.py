"""Lazy composition root for one console invocation."""

from dataclasses import dataclass
from functools import cached_property

from alembic.util.exc import CommandError
from sqlalchemy import Engine

from app.config.settings import Settings
from app.console.schemas import OutputFormat
from app.documents.resume_variant_selector import load_variants
from app.scoring.scoring_rules import ScoringRules, load_rules
from app.services.scan_sources import ScanService
from app.sources.demo import DemoConnector
from app.sources.registry import ConnectorRegistry
from app.tracker.db import create_engine_for, init_db
from app.tracker.migrations import DatabaseMigrationError
from app.tracker.uow import UnitOfWorkFactory, make_uow_factory


@dataclass
class ConsoleContext:
    """Dependencies built only by the command that needs them."""

    settings: Settings
    output_format: OutputFormat = OutputFormat.HUMAN
    no_color: bool = False

    @cached_property
    def engine(self) -> Engine:
        engine = create_engine_for(self.settings)
        try:
            init_db(engine)
        except CommandError:
            engine.dispose()
            raise DatabaseMigrationError("Alembic command failed") from None
        except Exception:
            engine.dispose()
            raise
        return engine

    @cached_property
    def uow_factory(self) -> UnitOfWorkFactory:
        return make_uow_factory(self.engine)

    @cached_property
    def registry(self) -> ConnectorRegistry:
        registry = ConnectorRegistry()
        registry.register(DemoConnector())
        return registry

    @cached_property
    def rules(self) -> ScoringRules:
        return load_rules()

    @cached_property
    def scan_service(self) -> ScanService:
        return ScanService(self.uow_factory, self.registry, self.rules, load_variants())
