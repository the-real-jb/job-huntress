"""Single transaction owner for recruiter posting graphs."""

from collections.abc import Callable
from types import TracebackType
from typing import Self, TypeAlias

from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import Session

from app.tracker.recruiter_repository import (
    EventRepository,
    FindingRepository,
    PostingRepository,
    ScanRepository,
    SourceRepository,
)


class PostingUnitOfWork:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory
        self._commit_requested = False

    def __enter__(self) -> Self:
        self._commit_requested = False
        self.session = self._session_factory()
        self.sources = SourceRepository(self.session)
        self.scans = ScanRepository(self.session)
        self.postings = PostingRepository(self.session)
        self.findings = FindingRepository(self.session)
        self.events = EventRepository(self.session)
        return self

    def commit(self) -> None:
        """Request a commit, performed only after a clean context exit."""
        self._commit_requested = True

    def rollback(self) -> None:
        self.session.rollback()

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 traceback: TracebackType | None) -> None:
        try:
            if exc_type is not None or not self._commit_requested:
                self.rollback()
            else:
                try:
                    self.session.commit()
                except BaseException:
                    self.rollback()
                    raise
        finally:
            self.session.close()


UnitOfWorkFactory: TypeAlias = Callable[[], PostingUnitOfWork]


def make_uow_factory(engine: Engine) -> UnitOfWorkFactory:
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    return lambda: PostingUnitOfWork(factory)
