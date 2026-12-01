"""One processing job: classification, extraction, grounding and the draft (section 3).

There is no retry policy: how often to retry and whether to reprocess manually are
undecided (U-20). A failed item keeps its original and stays visible in the inbox.
"""

from __future__ import annotations

import hashlib
import logging
import uuid

from app.core import clock
from app.core.contract import grounding, lexicon
from app.core.contract import models as m
from app.db import records
from app.db.database import Database
from app.extraction.base import (
    ExtractionInput,
    Extractor,
    ExtractorTimeout,
    ExtractorUnavailable,
)
from app.services import drafts

log = logging.getLogger("counter_copilot.processing")


class Processor:
    def __init__(self, database: Database, extractor: Extractor, draft_for_uncertain: bool = True):
        self.database = database
        self.extractor = extractor
        self.draft_for_uncertain = draft_for_uncertain

    def process_all(self) -> int:
        count = 0
        while self.process_next() is not None:
            count += 1
        return count

    def process_next(self) -> str | None:
        """Handle the oldest queued job. Returns its communication ID, or None if idle."""
        claimed = self._claim()
        if claimed is None:
            return None
        yard, communication_id, record = claimed
        try:
            self._process(yard, communication_id, record)
        except ExtractorTimeout:
            self._fail(yard, communication_id, m.FailureCode.MODEL_TIMEOUT)
        except ExtractorUnavailable:
            self._fail(yard, communication_id, m.FailureCode.MODEL_UNAVAILABLE)
        except grounding.StructuralRejection:
            self._fail(yard, communication_id, m.FailureCode.MODEL_OUTPUT_INVALID)
        except Exception as error:  # never lose the item; never log its content
            log.error("processing failed for %s: %s", communication_id, type(error).__name__)
            self._fail(yard, communication_id, m.FailureCode.INTERNAL_ERROR)
        return communication_id

    def _claim(self):
        with self.database.write() as db:
            job = db.execute(
                "SELECT j.yard_id, j.communication_id, c.record_json FROM processing_jobs j "
                "JOIN communications c USING (yard_id, communication_id) "
                "WHERE j.state = 'queued' ORDER BY j.created_at, j.job_id LIMIT 1"
            ).fetchone()
            if job is None:
                return None
            yard, communication_id = job["yard_id"], job["communication_id"]
            now = clock.text(clock.now())
            db.execute(
                "UPDATE processing_jobs SET state = 'processing' "
                "WHERE yard_id = ? AND communication_id = ?",
                (yard, communication_id),
            )
            db.execute(
                "UPDATE communication_status SET processing_state = 'processing', "
                "attempt_count = attempt_count + 1, processing_started_at = ?, updated_at = ? "
                "WHERE yard_id = ? AND communication_id = ?",
                (now, now, yard, communication_id),
            )
            self._audit(db, yard, communication_id, "queued", "processing")
        return yard, communication_id, m.CommunicationRecord.model_validate_json(job["record_json"])

    def _process(self, yard: str, communication_id: str, record: m.CommunicationRecord) -> None:
        source = grounding.Source.from_parsed(record.communication_id, record)
        raw = self.extractor.extract(
            ExtractionInput(
                subject=source.subject,
                body_text=source.body_text,
                quoted_spans=source.quoted_spans,
                is_reply=bool(record.thread.in_reply_to or record.thread.references),
            )
        )
        run_id = uuid.uuid4()
        try:
            grounded = grounding.ground_proposal(source, raw, run_id)
        except grounding.StructuralRejection as rejection:
            run = self._run(record, run_id, raw, None, rejection.failures)
            with self.database.write() as db:
                self._store_run(db, yard, run)
            raise
        run = self._run(record, run_id, raw, grounded, [])
        with self.database.write() as db:
            self._store_run(db, yard, run)
            now = clock.text(clock.now())
            db.execute(
                "UPDATE communication_status SET processing_state = 'completed', "
                "classification = ?, updated_at = ? "
                "WHERE yard_id = ? AND communication_id = ?",
                (grounded.classification.value, now, yard, communication_id),
            )
            db.execute(
                "UPDATE processing_jobs SET state = 'done' "
                "WHERE yard_id = ? AND communication_id = ?",
                (yard, communication_id),
            )
            if self.creates_draft(grounded):
                drafts.create(db, yard, communication_id, grounded)
            self._audit(db, yard, communication_id, "processing", "completed")

    def creates_draft(self, grounded: m.GroundedProposal) -> bool:
        """The table in contract section 3. An empty draft for a linked reply is optional
        ('may') and is not created."""
        match grounded.classification:
            case m.Classification.MATERIAL_REQUEST:
                return True
            case m.Classification.UNCERTAIN:
                return self.draft_for_uncertain  # U-13
            case m.Classification.FOLLOW_UP:
                return bool(grounded.lines)  # lines are never discarded
            case _:
                return False

    def _run(self, record, run_id, raw, grounded, failures) -> m.ExtractionRunRecord:
        return records.build(
            m.ExtractionRunRecord,
            {
                "run": {
                    "run_id": str(run_id),
                    "provider": self.extractor.provider,
                    "model_version": self.extractor.model_version,
                    "prompt_version": self.extractor.prompt_version,
                    "schema_version": m.SCHEMA_VERSION,
                    "parser_version": record.parser_version,
                    "grounding_version": grounding.GROUNDING_VERSION,
                    "lexicon_version": lexicon.LEXICON_VERSION,
                    "completed_at": clock.text(clock.now()),
                },
                "communication_id": str(record.communication_id),
                "raw_output": raw,
                "raw_output_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                "outcome": "rejected" if grounded is None else "grounded",
                "failures": [f.model_dump(mode="json") for f in failures],
                "grounded": None if grounded is None else grounded.model_dump(mode="json"),
            },
        )

    @staticmethod
    def _store_run(db, yard: str, run: m.ExtractionRunRecord) -> None:
        db.execute(
            "INSERT INTO extraction_runs VALUES (?, ?, ?, ?)",
            (yard, str(run.run.run_id), str(run.communication_id), run.model_dump_json()),
        )

    def _fail(self, yard: str, communication_id: str, code: m.FailureCode) -> None:
        with self.database.write() as db:
            db.execute(
                "UPDATE communication_status SET processing_state = 'failed_retryable', "
                "failure_code = ?, updated_at = ? WHERE yard_id = ? AND communication_id = ?",
                (code.value, clock.text(clock.now()), yard, communication_id),
            )
            db.execute(
                "UPDATE processing_jobs SET state = 'failed' "
                "WHERE yard_id = ? AND communication_id = ?",
                (yard, communication_id),
            )
            self._audit(db, yard, communication_id, "processing", "failed_retryable")

    @staticmethod
    def _audit(db, yard, communication_id, before, after) -> None:
        records.audit(
            db,
            yard,
            m.AuditAction.PROCESSING_CHANGED,
            actor_type="system",
            actor_id=None,
            entity_type="communication",
            entity_id=communication_id,
            previous_state=before,
            new_state=after,
        )
