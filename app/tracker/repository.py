from datetime import datetime

from sqlmodel import Session, col, select

from app.domain.enums import ApplicationStatus
from app.tracker.models import ApplicationPacketRow, AuditEvent, EmailScanState, JobLead


class JobRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, lead: JobLead) -> JobLead:
        self.session.add(lead)
        self.session.commit()
        self.session.refresh(lead)
        return lead

    def get(self, job_id: str) -> JobLead | None:
        return self.session.get(JobLead, job_id)

    def update(self, lead: JobLead) -> JobLead:
        self.session.add(lead)
        self.session.commit()
        self.session.refresh(lead)
        return lead

    def list(
        self, status: ApplicationStatus | None = None, grade: str | None = None
    ) -> list[JobLead]:
        statement = select(JobLead)
        if status is not None:
            statement = statement.where(JobLead.status == status)
        if grade is not None:
            statement = statement.where(JobLead.fit_grade == grade)
        statement = statement.order_by(col(JobLead.fit_score).desc())
        return list(self.session.exec(statement).all())

    def find_duplicate(
        self, company: str | None, role_title: str | None, source_url: str | None
    ) -> JobLead | None:
        # SQLAlchemy compiles `Column == None` to `IS NULL`, so this query
        # is safe from the classic "NULL != NULL" trap on its own. But a
        # genuine hazard remains one level up: `company`, `role_title`, and
        # `source_url` are *all* optional, and `app.parsing.job_parser`
        # never populates `company` at all (see its module docstring) --
        # so "all three None" is the common case for a freshly-parsed job,
        # not a rare edge case. If every argument is None, `IS NULL AND IS
        # NULL AND IS NULL` matches *every* row that also has all three
        # columns NULL, regardless of whether the underlying postings have
        # anything in common. Treating that as "found a duplicate" would
        # silently collapse every distinct unparsed job into a single
        # record after the first one -- a real data-loss bug, not a
        # theoretical one. There is no genuine match signal when all three
        # inputs are None, so we refuse to call it a duplicate instead of
        # letting SQL's NULL-matching semantics manufacture a false
        # positive.
        if company is None and role_title is None and source_url is None:
            return None
        statement = select(JobLead).where(
            JobLead.company == company,
            JobLead.role_title == role_title,
            JobLead.source_url == source_url,
        )
        return self.session.exec(statement).first()

    def add_packet(self, packet: ApplicationPacketRow) -> ApplicationPacketRow:
        self.session.add(packet)
        self.session.commit()
        self.session.refresh(packet)
        return packet

    def add_audit(self, event: AuditEvent) -> None:
        self.session.add(event)
        self.session.commit()

    def get_scan_state(
        self, imap_host: str, imap_user: str, folder: str
    ) -> EmailScanState | None:
        statement = select(EmailScanState).where(
            EmailScanState.imap_host == imap_host,
            EmailScanState.imap_user == imap_user,
            EmailScanState.folder == folder,
        )
        return self.session.exec(statement).first()

    def save_scan_state(
        self, imap_host: str, imap_user: str, folder: str, last_seen_uid: int
    ) -> EmailScanState:
        """Create or update the (host, user, folder) row with `last_seen_uid`.

        `last_seen_uid` must be the *highest* UID processed so far, never a
        lower value -- callers (see `app.services.scan_inbox.scan_inbox`)
        already track that via a running max, so this always overwrites
        rather than merging, matching one row per mailbox folder.
        """
        existing = self.get_scan_state(imap_host, imap_user, folder)
        if existing is not None:
            existing.last_seen_uid = last_seen_uid
            existing.last_scanned_at = datetime.now()
            self.session.add(existing)
            self.session.commit()
            self.session.refresh(existing)
            return existing
        state = EmailScanState(
            imap_host=imap_host,
            imap_user=imap_user,
            folder=folder,
            last_seen_uid=last_seen_uid,
        )
        self.session.add(state)
        self.session.commit()
        self.session.refresh(state)
        return state
