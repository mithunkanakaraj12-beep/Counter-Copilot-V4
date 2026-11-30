# Counter Copilot V4 v0.1 ground-truth benchmark

Revision 4, approved by the project owner on 2026-11-28 (D-016). 30 synthetic emails and
32 expected material lines. **No AI model has been evaluated, and no scorer is implemented.**

| File | Role |
|---|---|
| `ground_truth.json` | **Canonical.** Every label, classification, quote, occurrence, role, line source, candidate and warning |
| `approved-matrix-revision-4.txt` | The text the owner approved, byte for byte |
| `cases/TC-nnn/input.eml` | The synthetic email. Never regenerated |
| `cases/TC-nnn/label.proposal.json` | Generated: expected model output |
| `cases/TC-nnn/reference.grounded.json` | Generated: reference grounding of that proposal |
| `compatibility.json`, `docs/BENCHMARK_COMPATIBILITY.md` | Generated reference report |
| `gemini_labels.json` | Original labels, superseded by `ground_truth.json`. Historical evidence; do not edit |

The approved text calls itself a proposed document and lists remaining decisions, because it
is kept exactly as reviewed. Approval and the final decisions below close it. Where they
differ, the decisions below apply.

## Final owner decisions (2026-11-28)

1. `supports` is approved on the twelve ambiguous fields that have one quote. It means the
   quote supports the ambiguous field interpretation, not a resolved value.
2. Line source quotes participate in material-line recall evaluation, compared on source,
   exact quote text, occurrence and role.
3. Predicted material lines are matched one-to-one against the 32 expected lines. Line
   order, evidence quote order and candidate order are not scored. Roles must match exactly.
4. Exact code-point offsets and occurrence location are covered by deterministic
   reference-parser tests. Server-computed offsets are not scored as model output.
5. Accuracy thresholds (U-22) stay open until a real model baseline is measured.

Also in force from the approved text: job details are unscored; `framing pkg` (TC-024) is
outside the recall denominator; attachment warnings are not scored for TC-024 or TC-029;
application warnings (TC-027 to TC-029) are expected but untested and excluded from
reference-parser evaluation.

## Not yet defined

A future scorer needs a rule for pairing a predicted line with an expected line when its
line source quote is not identical. No such rule has been approved.

## Changing the benchmark

Labels change only through a new owner-approved revision: add its approved text, update
`ground_truth.json`, update the digests in `test_benchmark.py`, then run
`python contracts/v0_1/build_benchmark.py`. Never edit generated files by hand.
