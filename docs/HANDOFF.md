# Counter Copilot V4 — Handoff

## Current status
Repository organization and specification branch only. No application code has been implemented or tested. External integrations are not connected.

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
- Application tests: none; no application code exists.
- Provider integrations: not connected.
- Customer data: none authorized/configured.

## Contract proposal v0.1, revision for independent review
- Branch: work/backend-foundation (PR #2, not approved, not to be merged without the owner)
- Files changed on the branch: docs/ (DATA_CONTRACT, DECISIONS, HANDOFF, ARCHITECTURE, BENCHMARK_COMPATIBILITY), contracts/v0_1/, tests/fixtures/synthetic_yard.json, .github/workflows/contract.yml
- Decisions: D-014 approved (owner decisions of 2026-11-26) and applied. D-013, the contract itself, is still proposed. D-015 (two separate 500-line limits) approved 2026-11-28 and applied. D-016 (ground-truth benchmark, Revision 4) approved 2026-11-28 and applied. D-017 (no employee acknowledgment for `conflicting_redelivery`) approved 2026-11-28 and applied. D-018 (an unresolved conflict blocks approval and mark handled, stays in the default view and is never recorded as acknowledged) approved 2026-11-28 and applied to the contract. D-019 (inbox queue, revision history, false-positive IDs) approved 2026-11-28 and applied to the contract; three of its implementation readings ratified by the owner on 2026-11-29. D-020 (conflicts that arrive after a decision) approved 2026-11-29 and recorded in the documents; one requirement, showing the conflict on linked-message entries, is not yet in the contract schema.
- Review: ChatGPT verified commit `924f469` and its CI runs and raised five items; the follow-up changes after it, including the benchmark reconciliation and D-017 to D-020, have not been reviewed by ChatGPT. The owner reports confirming the D-018 commit `6ff42fb` and its CI runs.
- Tests: see the latest `contract` workflow run on the branch. All checks concern the contract and reference functions; no application exists.
- QA matrix (`contracts/v0_1/qa/matrix.json`): 57 tests defined. 31 have reference-function coverage, 17 contract-shape coverage only, 8 need an application, and 1 (LIN-001, line recall) is an open model-quality gate. **None has been run against an application.**
- Benchmark (`contracts/v0_1/benchmark/ground_truth.json`, D-016): 30 approved cases with 32 expected material lines; all 30 are reproduced by the reference grounding rules (`docs/BENCHMARK_COMPATIBILITY.md`). Application warnings (cases 27-29) are untested. No model was evaluated and no scorer exists. The earlier labels in `gemini_labels.json` are superseded and kept unchanged.
- M0 is **not** complete. Remaining gates:
  1. ChatGPT independent review, including the benchmark reconciliation, D-017 to D-020, the 6 QA pass-condition changes marked in the matrix and the interpretations in contract section 16.
  2. Claude 2 confirms the interfaces against frontend requirements and code, including the D-018 changes: the new blocker code, no acknowledgment control for `conflicting_redelivery`, disabled mark handled, and handled items appearing in `needs_review`. Also the D-019 changes: the narrower `needs_review` view, `RevisionDetail.content` without `current`, no line ID on `add_line`, and the decision ID errors. Generated TypeScript types do not express the schema's conditional rules.
  3. D-020 linked-message visibility: add a conflict field to `LinkedMessage` (a schema change that needs owner authorization).
  4. Owner approves the contract (D-013).
- Branch protection (N-6): met. The "Protect main" ruleset is active, requires a pull request and the `contract-python` and `contract-typescript` checks, and has no bypass actors (read through the GitHub API on 2026-11-28). It requires no approving review and no up-to-date branch, so it does not enforce gates 1-4.
- Conflicting redelivery, future work: the resolution workflow (who resolves, what they see, how the flag clears; U-04). Until it exists, a conflict permanently blocks approval and mark handled.
- Conflicting redelivery after a decision (D-020, approved): earlier approvals and handling records are kept and nothing is revoked or reopened automatically; a conflict on a linked message does not block a request originating from another message. Limitations are in contract section 16.
- Backend requirements without code: keep earlier approvals and handling records when a conflict arrives, refuse both calls inside their transaction, add the warning and blocker to the request, select and count the default view as `reference/inbox.py` describes, store revisions as `reference/history.py` describes, and run `reference/decisions.py` inside the decision transaction.
- Separate open gate, before any pilot: line recall measured with a real model (LIN-001). This needs a scorer, including an approved rule for pairing predicted and expected lines whose line source quotes differ; thresholds are open (U-22).
- Open decisions: contract section 17.
- Next action and owner: owner decides whether to authorize the D-020 schema change; ChatGPT reviews the branch; Claude 2 confirms the interfaces; owner then decides on D-013.

## Session close-out template
- Branch/commit:
- Files changed:
- Decisions:
- Tests run and exact result:
- Tests not run:
- Open issues/blockers:
- Next action and owner:
