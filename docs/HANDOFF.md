# Counter Copilot V4 — Handoff

## Current status
Data contract v0.1 is **approved and frozen** (D-013, 2026-11-29). Backend Phase 1, a development-only synthetic slice, is on branch `impl/backend-synthetic-intake` and awaits review (see below). No frontend code is recorded here. External integrations are not connected.

## Repository
- Repository: mithunkanakaraj12-beep/Counter-Copilot-V4
- Default branch: main
- Working branches: work/backend-foundation (contract), work/frontend-review-shell

## Workstream ownership proposal
- Claude 1: backend, data contract implementation, extraction, catalog/inventory/pricing rules, approval state machine, backend tests.
- Claude 2: frontend, email/SMS/voice adapters, infrastructure/deployment configuration, integration tests.
- ChatGPT: independent review and test design.
- Gemini: transcription/extraction benchmarking using synthetic data.
- Project owner: scope/contract approvals, repository governance, account setup, customer discovery, merges, and coordination of a competent technical operator for live deployment.

Do not assume chat assistants share memory, files, credentials, or execution environments. Confirm each one's actual ability to run code and integration tests.

## Immediate next actions
1. Review V4_SCOPE.md, ARCHITECTURE.md, DATA_CONTRACT.md, and DECISIONS.md.
2. Confirm exact framework versions and typed API schemas.
3. Verify target yard phone, email, messaging, inventory, and pricing systems before promising connectors.
4. Claude 1 creates backend skeleton, canonical schemas, synthetic fixtures, and tests.
5. Claude 2 creates minimal frontend shell and mocked adapters against the approved contract.
6. Identify the real technical operator for environment setup, live connections, deployment, monitoring, and incident response.
7. Plan first pilot as the smallest complete, customer-authorized workflow.

## Tests and integrations
- Repository structure: scaffolded on this setup branch; review before merging.
- Application tests: backend tests on `impl/backend-synthetic-intake` (`python -m pytest tests`, workflow `backend`). Synthetic data only.
- Provider integrations: not connected.
- Customer data: none authorized/configured.

## Data contract v0.1: approved and frozen
- Frozen baseline: commit `596679f52abc9f5efafac63525c5d904d50d92cf` (D-013). Later commits that only record the approval do not change it.
- Branch: work/backend-foundation (PR #2 is open and unmerged, so `main` does not contain the contract; not to be merged without the owner)
- Files changed on the branch: docs/ (DATA_CONTRACT, DECISIONS, HANDOFF, ARCHITECTURE, BENCHMARK_COMPATIBILITY), contracts/v0_1/, tests/fixtures/synthetic_yard.json, .github/workflows/contract.yml
- Decisions: D-014 approved (owner decisions of 2026-11-26) and applied. D-013, the contract itself, approved 2026-11-29 and frozen. D-015 (two separate 500-line limits) approved 2026-11-28 and applied. D-016 (ground-truth benchmark, Revision 4) approved 2026-11-28 and applied. D-017 (no employee acknowledgment for `conflicting_redelivery`) approved 2026-11-28 and applied. D-018 (an unresolved conflict blocks approval and mark handled, stays in the default view and is never recorded as acknowledged) approved 2026-11-28 and applied to the contract. D-019 (inbox queue, revision history, false-positive IDs) approved 2026-11-28 and applied to the contract; three of its implementation readings ratified by the owner on 2026-11-29. D-020 (conflicts that arrive after a decision) approved 2026-11-29 and applied to the contract, including the separately authorized `LinkedMessage.has_conflicting_redelivery` field.
- Reviews on record: ChatGPT verified commit `924f469` and its CI runs and raised five items. The owner reports confirming the D-018 commit `6ff42fb` and its CI runs, and reports Claude 2's frontend compatibility review of `dad3a9b` as "frontend-ready with minor deferred issues", with no blockers (the deferred issues are not recorded here). No ChatGPT review of the changes after `924f469`, and no frontend review of the baseline's later `LinkedMessage` field, is recorded here.
- Tests: see the latest `contract` workflow run on the branch. Those checks concern the contract and reference functions, not an application.
- QA matrix (`contracts/v0_1/qa/matrix.json`): 57 tests defined. 31 have reference-function coverage, 17 contract-shape coverage only, 8 need an application, and 1 (LIN-001, line recall) is an open model-quality gate. **None has been run against an application.**
- Benchmark (`contracts/v0_1/benchmark/ground_truth.json`, D-016): 30 approved cases with 32 expected material lines; all 30 are reproduced by the reference grounding rules (`docs/BENCHMARK_COMPATIBILITY.md`). Application warnings (cases 27-29) are untested. No model was evaluated and no scorer exists. The earlier labels in `gemini_labels.json` are superseded and kept unchanged.
- Contract-review gates: **complete**, closed by the owner's approval of D-013 on 2026-11-29. These were the remaining gates listed for M0:
  1. Independent review (ChatGPT): closed by the owner. "Reviews on record" above says what was checked.
  2. Frontend compatibility (Claude 2): closed by the owner, on the same basis.
  3. Owner approval of the contract (D-013): given.
- Carried into implementation: the six revised QA pass conditions are still not marked as reviewer-agreed in `qa/matrix.json`; the interpretations in contract section 16 are part of the baseline; generated TypeScript types do not express the schema's conditional rules.
- Branch protection (N-6): met. The "Protect main" ruleset is active, requires a pull request and the `contract-python` and `contract-typescript` checks, and has no bypass actors (read through the GitHub API on 2026-11-28). It requires no approving review and no up-to-date branch, so it does not by itself enforce owner approval of a merge.
- Conflicting redelivery, future work: the resolution workflow (who resolves, what they see, how the flag clears; U-04). Until it exists, a conflict permanently blocks approval and mark handled.
- Conflicting redelivery after a decision (D-020, approved): earlier approvals and handling records are kept and nothing is revoked or reopened automatically; a conflict on a linked message does not block a request originating from another message. Limitations are in contract section 16.
- Backend requirements without code: keep earlier approvals and handling records when a conflict arrives, set each linked entry's conflict flag from that message, refuse both calls inside their transaction, add the warning and blocker to the request, select and count the default view as `reference/inbox.py` describes, store revisions as `reference/history.py` describes, and run `reference/decisions.py` inside the decision transaction.
- Required before live-data pilot use (unchanged by D-013):
  - Retention (U-04), including message identity, deletion, encryption and quarantine access. Synthetic data only until it is decided.
  - Line recall measured with a real model (LIN-001). This needs a scorer, including an approved rule for pairing predicted and expected lines whose line source quotes differ; thresholds are open (U-22).
- Open decisions, not decided by D-013: contract section 17. Check each row's "Needed before" before starting that work.
- Next phase: implementation against the frozen baseline (Claude 1: backend; Claude 2: frontend). Merging PR #2 remains a separate owner decision.

## Backend Phase 1 (synthetic vertical slice)
- Branch: `impl/backend-synthetic-intake`, started from `3afc446`. It is stacked on `work/backend-foundation`; merging into that branch would change PR #2, so it needs the owner.
- Run instructions, implemented operations, stand-ins and limits: `backend/README.md`.
- Not implemented: request editing, decisions, handling, manual drafts. The QA matrix has not been scored against the application.
- Open decisions touched by stand-ins (none decided): U-01, U-02, U-03, U-13, U-19, U-20. No retention behaviour (U-04) and no model provider (N-7) exist.
- Next: independent review (ChatGPT), frontend integration (Claude 2), then request editing if the owner approves the next phase.

## Session close-out template
- Branch/commit:
- Files changed:
- Decisions:
- Tests run and exact result:
- Tests not run:
- Open issues/blockers:
- Next action and owner:
