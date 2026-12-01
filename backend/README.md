# Backend

**Proposed owner:** Claude 1.

Phase 1 is a **development-only, synthetic-data** slice of data contract v0.1:

synthetic email → preserved original → classification → material extraction → catalog comparison → reviewable draft.

It must not receive real mail or customer data. Employee sign-in (U-01), adapter authentication (U-02) and retention (U-04) are undecided.

## Run

Python 3.13. All commands start at the repository root.

```sh
python -m pip install -r backend/requirements-test.txt
python -m pytest tests                      # backend tests
cd backend
python -m app.cli demo                      # whole workflow over real HTTP, throwaway database
```

A server you can call, in one terminal:

```sh
cd backend
export CC_DEV_ADAPTER_TOKEN=$(python -c "import secrets; print(secrets.token_urlsafe(24))")
export CC_DEV_EMPLOYEE_TOKEN=$(python -c "import secrets; print(secrets.token_urlsafe(24))")
echo "$CC_DEV_ADAPTER_TOKEN"; python -m app.cli serve
```

The server prints both tokens and the yard ID. In a second terminal, export the printed adapter token, then:

```sh
cd backend
export CC_DEV_ADAPTER_TOKEN=...             # as printed by the server
python -m app.cli send ../tests/fixtures/emails/normal.eml --message-id demo-1
curl -b "cc_session=<employee token>" http://127.0.0.1:8000/api/v1/yards/<yard_id>/inbox
```

The environment is read directly; no `.env` file is loaded. The database is `var/counter_copilot_dev.sqlite3` (`CC_SQLITE_PATH` overrides it). Delete it to start over. `CC_AUTO_PROCESS=0` leaves messages queued until `python -m app.cli process`.

## For the frontend

| Implemented | Not implemented (answers 404) |
|---|---|
| `getHealth`, `ingestEmailEvent`, `getCurrentUser`, `listInbox`, `getInboxCounts`, `getCommunication`, `downloadOriginal`, `getRequest`, `listRevisions`, `getRevision`, `searchSkus` | `editRequest`, `decideRequest`, `changeHandling`, `createRequestManually` |

- Shapes come from `contracts/v0_1/openapi.yaml`. Nothing is added to it.
- There is no sign-in endpoint. Send the cookie `cc_session=<employee token>`. This is a stub, not the U-01 decision.
- The server sends no CORS headers. A browser app needs a same-origin development proxy to `127.0.0.1:8000`.
- The stub user holds `communication:read`, `communication:read_original`, `request:read` and `catalog:read`.
- `handling.mark_handled_allowed` can be true although `changeHandling` is not implemented yet.
- Only the `needs_review` count has a rule in the contract. The other counts and the request summary counts other than `blocker_count` are provisional.

## Layout

| Path | Contents |
|---|---|
| `app/core` | Settings and stubs, errors, and the import of the frozen contract code |
| `app/db` | SQLite schema, transactions, audit rows |
| `app/extraction` | The adapter interface and the deterministic rules adapter |
| `app/services` | Intake, parsing, processing, matching, drafts, warnings and blockers, read views |
| `app/api` | Routes, authentication stubs, multipart and query validation |

The contract's models, parser, grounding and comparison rules are imported from `contracts/v0_1`, not copied.

A real model adapter implements `Extractor` in `app/extraction/base.py`: message text in, `ExtractionProposal` JSON out. Its output is validated and grounded like any other. No provider is chosen.

## Phase 1 stand-ins and limits

- Starlette and SQLite stand in for the FastAPI and PostgreSQL proposed in `docs/ARCHITECTURE.md`. There are no migrations.
- The rules adapter is a pattern matcher for synthetic mail. Its accuracy has not been evaluated.
- Candidate ranking (`retrieval-1` in `app/services/matching.py`) is a placeholder while matching rules are undecided (U-19).
- `uncertain` mail gets a flagged draft, following contract section 3, while U-13 is open.
- A failed item is not retried (U-20). A job left in `processing` by a crash is not recovered.
- Nothing is deleted (U-04). There is no rate limiting.
- The inbox reads every item of a yard on each request.
- Warnings and blockers for a selected or removed line arrive with request editing.
- With the frozen grounding rules, a `-` after a line ending in a number reads as a range, and `Job #BH-12` is not accepted without a space. Both leave the field ambiguous.
