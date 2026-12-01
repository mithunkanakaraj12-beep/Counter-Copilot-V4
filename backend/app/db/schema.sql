-- Phase 1 persistence for synthetic development data (SQLite).
-- ARCHITECTURE.md proposes PostgreSQL; this schema keeps the same relational shape.
-- Every business row has a yard_id and every reference includes it, so a row cannot point
-- into another yard. Retention and deletion are undecided (U-04): nothing here deletes.

CREATE TABLE IF NOT EXISTS yards (
    yard_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    timezone TEXT NOT NULL,
    catalog_version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS yard_mailboxes (
    yard_id TEXT NOT NULL REFERENCES yards (yard_id),
    address TEXT NOT NULL,
    PRIMARY KEY (yard_id, address)
);

CREATE TABLE IF NOT EXISTS skus (
    yard_id TEXT NOT NULL REFERENCES yards (yard_id),
    sku_id TEXT NOT NULL,
    code TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    PRIMARY KEY (yard_id, sku_id)
);

-- The preserved original bytes. Written once.
CREATE TABLE IF NOT EXISTS originals (
    yard_id TEXT NOT NULL REFERENCES yards (yard_id),
    storage_key TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    content BLOB NOT NULL,
    stored_at TEXT NOT NULL,
    PRIMARY KEY (yard_id, storage_key)
);

-- The immutable communication record, including server-derived parsed content.
CREATE TABLE IF NOT EXISTS communications (
    yard_id TEXT NOT NULL REFERENCES yards (yard_id),
    communication_id TEXT NOT NULL,
    integration_id TEXT NOT NULL,
    external_message_id TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    record_json TEXT NOT NULL,
    content_fingerprint TEXT NOT NULL,
    rfc_message_id TEXT,
    provider_thread_id TEXT,
    sender_address TEXT,
    received_at TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    PRIMARY KEY (communication_id),
    UNIQUE (yard_id, communication_id),
    UNIQUE (yard_id, integration_id, external_message_id),
    FOREIGN KEY (yard_id, storage_key) REFERENCES originals (yard_id, storage_key)
);

-- Reply headers as written, so a reply that arrives before its original still links.
CREATE TABLE IF NOT EXISTS message_refs (
    yard_id TEXT NOT NULL,
    communication_id TEXT NOT NULL,
    ref TEXT NOT NULL,
    PRIMARY KEY (yard_id, communication_id, ref),
    FOREIGN KEY (yard_id, communication_id)
        REFERENCES communications (yard_id, communication_id)
);

-- Mutable processing state, kept apart from the immutable record.
CREATE TABLE IF NOT EXISTS communication_status (
    yard_id TEXT NOT NULL,
    communication_id TEXT NOT NULL,
    processing_state TEXT NOT NULL,
    classification TEXT,
    failure_code TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    processing_started_at TEXT,
    has_conflicting_redelivery INTEGER NOT NULL DEFAULT 0
        CHECK (has_conflicting_redelivery IN (0, 1)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (yard_id, communication_id),
    FOREIGN KEY (yard_id, communication_id)
        REFERENCES communications (yard_id, communication_id)
);

CREATE TABLE IF NOT EXISTS possible_duplicates (
    yard_id TEXT NOT NULL,
    communication_id TEXT NOT NULL,
    other_id TEXT NOT NULL,
    PRIMARY KEY (yard_id, communication_id, other_id),
    FOREIGN KEY (yard_id, communication_id)
        REFERENCES communications (yard_id, communication_id),
    FOREIGN KEY (yard_id, other_id) REFERENCES communications (yard_id, communication_id)
);

-- Reliable links only (reply headers or provider thread ID), stored in both directions.
CREATE TABLE IF NOT EXISTS communication_links (
    yard_id TEXT NOT NULL,
    communication_id TEXT NOT NULL,
    other_id TEXT NOT NULL,
    link_basis TEXT NOT NULL CHECK (link_basis IN ('reply_headers', 'provider_thread')),
    PRIMARY KEY (yard_id, communication_id, other_id),
    FOREIGN KEY (yard_id, communication_id)
        REFERENCES communications (yard_id, communication_id),
    FOREIGN KEY (yard_id, other_id) REFERENCES communications (yard_id, communication_id)
);

CREATE TABLE IF NOT EXISTS processing_jobs (
    job_id TEXT PRIMARY KEY,
    yard_id TEXT NOT NULL,
    communication_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued', 'processing', 'done', 'failed')),
    created_at TEXT NOT NULL,
    UNIQUE (yard_id, communication_id),
    FOREIGN KEY (yard_id, communication_id)
        REFERENCES communications (yard_id, communication_id)
);

CREATE TABLE IF NOT EXISTS delivery_attempts (
    attempt_id TEXT PRIMARY KEY,
    yard_id TEXT NOT NULL REFERENCES yards (yard_id),
    outcome TEXT NOT NULL,
    record_json TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);

-- Conflicting or rejected submissions. No API route reads this table.
CREATE TABLE IF NOT EXISTS quarantine (
    yard_id TEXT NOT NULL REFERENCES yards (yard_id),
    quarantine_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL REFERENCES delivery_attempts (attempt_id),
    communication_id TEXT,
    sha256 TEXT NOT NULL,
    content BLOB NOT NULL,
    metadata BLOB,
    received_at TEXT NOT NULL,
    PRIMARY KEY (yard_id, quarantine_id),
    FOREIGN KEY (yard_id, communication_id)
        REFERENCES communications (yard_id, communication_id)
);

CREATE TABLE IF NOT EXISTS security_log (
    entry_id TEXT PRIMARY KEY,
    record_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    audit_id TEXT PRIMARY KEY,
    yard_id TEXT NOT NULL REFERENCES yards (yard_id),
    record_json TEXT NOT NULL
);

-- Raw model output stays here, apart from the grounded result, and is never served.
CREATE TABLE IF NOT EXISTS extraction_runs (
    yard_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    communication_id TEXT NOT NULL,
    record_json TEXT NOT NULL,
    PRIMARY KEY (yard_id, run_id),
    FOREIGN KEY (yard_id, communication_id)
        REFERENCES communications (yard_id, communication_id)
);

CREATE TABLE IF NOT EXISTS requests (
    yard_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    origin_communication_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    review_state TEXT NOT NULL,
    content_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (yard_id, request_id),
    UNIQUE (request_id),
    -- One communication yields at most one origin request.
    UNIQUE (yard_id, origin_communication_id),
    FOREIGN KEY (yard_id, origin_communication_id)
        REFERENCES communications (yard_id, communication_id),
    FOREIGN KEY (yard_id, run_id) REFERENCES extraction_runs (yard_id, run_id)
);

CREATE TABLE IF NOT EXISTS revisions (
    yard_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    content_json TEXT NOT NULL,
    PRIMARY KEY (yard_id, request_id, version),
    FOREIGN KEY (yard_id, request_id) REFERENCES requests (yard_id, request_id)
);

-- Write-once and append-only tables refuse changes inside the database too.
CREATE TRIGGER IF NOT EXISTS originals_no_update BEFORE UPDATE ON originals
BEGIN SELECT RAISE(ABORT, 'originals are write-once'); END;
CREATE TRIGGER IF NOT EXISTS originals_no_delete BEFORE DELETE ON originals
BEGIN SELECT RAISE(ABORT, 'originals are write-once'); END;
CREATE TRIGGER IF NOT EXISTS communications_no_update BEFORE UPDATE ON communications
BEGIN SELECT RAISE(ABORT, 'communication records are write-once'); END;
CREATE TRIGGER IF NOT EXISTS communications_no_delete BEFORE DELETE ON communications
BEGIN SELECT RAISE(ABORT, 'communication records are write-once'); END;
CREATE TRIGGER IF NOT EXISTS quarantine_no_update BEFORE UPDATE ON quarantine
BEGIN SELECT RAISE(ABORT, 'quarantine is append-only'); END;
CREATE TRIGGER IF NOT EXISTS quarantine_no_delete BEFORE DELETE ON quarantine
BEGIN SELECT RAISE(ABORT, 'quarantine is append-only'); END;
CREATE TRIGGER IF NOT EXISTS attempts_no_update BEFORE UPDATE ON delivery_attempts
BEGIN SELECT RAISE(ABORT, 'delivery attempts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS attempts_no_delete BEFORE DELETE ON delivery_attempts
BEGIN SELECT RAISE(ABORT, 'delivery attempts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS runs_no_update BEFORE UPDATE ON extraction_runs
BEGIN SELECT RAISE(ABORT, 'extraction runs are append-only'); END;
CREATE TRIGGER IF NOT EXISTS runs_no_delete BEFORE DELETE ON extraction_runs
BEGIN SELECT RAISE(ABORT, 'extraction runs are append-only'); END;
CREATE TRIGGER IF NOT EXISTS revisions_no_update BEFORE UPDATE ON revisions
BEGIN SELECT RAISE(ABORT, 'revisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS revisions_no_delete BEFORE DELETE ON revisions
BEGIN SELECT RAISE(ABORT, 'revisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS conflict_never_cleared
BEFORE UPDATE OF has_conflicting_redelivery ON communication_status
WHEN OLD.has_conflicting_redelivery = 1 AND NEW.has_conflicting_redelivery = 0
-- v0.1 defines no resolution workflow, so nothing may clear a conflict.
BEGIN SELECT RAISE(ABORT, 'v0.1 cannot clear a conflicting redelivery'); END;
