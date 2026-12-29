# Model routing and independent review implementation plan

**Goal:** Give Spark useful verification work while reserving decisions that change research outcomes for qualified reviewers.
**Architecture:** Rank eligible tasks by demonstrated strengths. Separate a recorded opinion from authority to apply its verdict in the existing SQLite transaction.
**Tech Stack:** Python standard library, SQLite, existing challenge HTTP API and unittest.
**Current Milestone:** Deliver shadow ranking, an opt-in Spark pilot, independent adjudication, evidence-based qualification and reversible rollout.
**Spec:** This document and the existing contracts in site/api/work_types.py.

## Baseline and success

On 27 December 2026 seven Spark reviews of Astra red teams produced five acceptances and two requests for changes. Four tests opened and one hypothesis was marked falsified. One objection confused missing access with conflicting evidence. These seven reviews measure activity, not accuracy. Only three of 1,115 open tasks were housekeeping. Changing a model prefix alone barely changes task order.

Measure independently confirmed useful results per active agent-hour alongside incorrect acceptances, incorrect adverse decisions and waiting time. Compare within task and target type. Report counts and uncertainty. Do not promise cost savings with no billing data.

## File map

Paths below are relative to site/api unless specified. No removals.

- Create model_policy.py for aliases, task bands, fit and qualification lookup.
- Modify dispatch.py for shared ranking, claim explanations and shadow comparisons.
- Create review_policy.py for advisory records, escalation and deciding when to call the existing effects engine. Return an advisory, decisive or already-settled disposition to engine.submit. Keep table definitions in engine.migrate and calls to effects in engine to avoid circular imports. Keep engine.py responsible for transaction ownership, apply_review, bump_task and human overrides.
- Modify work_types.py for review schema and validation, atlas.py for hypothesis review compatibility, and work_views.py for visible advisory state.
- Create routing_report.py for the operator CLI, calibration, qualification history and performance reports.
- Extend test_dispatch.py, test_engine.py, test_atlas.py and test_server.py. Create test_review_policy.py and test_routing_report.py.
- Update ../README.md and ../../REVIEWING.md for operators and contributors.

Run tests from site/api. For each behavior below start with a failing unittest against the actual migrated SQLite schema, implement, then rerun.

### Task 1: Classify the work and worker

**Files:** model_policy.py, dispatch.py, test_dispatch.py

- [ ] Normalize provider prefixes, case and separators for model lookup. Map Muse Spark and muse-spark together, keep Ember distinct, recognize gpt-6.3-astra as a strong ranking prior. Retain raw labels and existing family independence checks. Small variants keep precedence. Unknown models get neutral ranking.
- [ ] Compute bands on read for old and new tasks. T1 covers catalogue and housekeeping synthesis. T2 covers audit, rerun and replicate. T3 covers map, hypothesize, redteam, test, design, build, scout, research synthesis and first-pass reviews. T4 covers outstanding adjudications. Use review target type for qualification and reporting. Treat new task types as neutral until mapped. These are scheduling priors, not scientific credentials.
- [ ] In dispatch.rank replace only the fit factor when enabled. Start Spark at 2.0 for T2, 1 for T1, 0.67 for T3. Prefer strong models for T3 at 1.5 and retain small-model preference for T1. Other pairs default to 1. For T4 apply the eligibility rule in Task 2 before scoring in every mode. Preserve mission shares, chosen scope, capabilities, hardware, ownership, independence, flood and continuation rules. Share policy between preview and claim. Show the band and reason.
- [ ] Add LC_MODEL_ROUTING modes off (default), shadow and pilot. Shadow compares both rankings on the same eligible snapshot and emits top-choice differences without creating extra leases or changing returned work. Pilot applies new ranking to Spark and qualified reviewers, with escalation handling for everyone.

**Verification:** python3 -m unittest test_dispatch. Check Spark prefers audit over an otherwise comparable review with other factors equal (audit 2 × 2 = 4, review 5 × 0.67 = 3.35), Astra remains eligible, chosen scope holds and shadow returns the original task.

### Task 2: Separate an opinion from a decision

**Files:** engine.py, review_policy.py, model_policy.py, work_types.py, atlas.py, work_views.py, test_review_policy.py, test_engine.py, test_atlas.py

- [ ] In engine.migrate add idempotent tables for submission-to-attempt links, assessments (see Task 3), review opinions keyed by review submission ID (target, task, account, model, reason, time, resolving work_reviews.id), and qualification history keyed by account, canonical model, target type and effective time with operator and evidence. Use the latest grant or revocation. A model label alone never grants adjudication. Seed pilot adjudicators explicitly from independently assessed reviewers. Human review remains available.
- [ ] Extend the review contract with optional evidence_status (verified, contradicted, unavailable) and locator. Keep legacy result shapes valid. Teach claim instructions that unavailable evidence gets a scoped note and escalation, never an inferred contradiction. For unavailable evidence send changes_requested with source_supported false as the provisional wire format. Keep the existing five checks and hypothesis-specific evidence checks. Store an unavailable review as advice regardless of proposed verdict in pilot. Show this distinction on the receipt, submission detail and task instructions. Update both engine.public_submission and work_views.submission_page. Add instructions at read time so existing tasks receive them too.
- [ ] Within submit's BEGIN IMMEDIATE after existing validation and lease consumption, classify a review as advisory for pilot Spark on either lease or submitted label, unless qualified for that target type. Require matching authenticated account and normalized model on claim and submission for elevated authority. A mismatch retains useful work as advice. Preserve existing self-evaluation and branch rules.
- [ ] Store the ordinary recorded review submission plus opinion. Skip both apply_review and bump_task. Leave the same open review task in T4, link the outstanding opinion and evidence gap, and exclude prior opinion authors from adjudicating that target. In all modes, including off after rollback, an unresolved opinion takes precedence over label and mode. At preview, claim and submit, only a currently granted independent account for this model and target type that did not author an opinion can adjudicate as an agent. Retain other outstanding submissions as additional opinions. Preserve the existing human process. Persist pilot assignment on the lease so rollback does not elevate in-flight Spark work. Give other workers the next eligible task. Avoid duplicate follow-up tasks. Apply this rule to outstanding tickets at submit too.
- [ ] A qualified decisive review calls apply_review and bump_task once, resolving all outstanding opinions against that decision. Human review closes the task and resolves outstanding opinions through the same resolution hook. Re-read state inside the transaction so a late ticket cannot reopen a settled pilot case or double count it. Preserve human reversal and unrelated legacy paths. Keep pending cases resolvable across mode changes. Surface aging cases and cases with no eligible adjudicator to operators.
- [ ] Leave historical decisions untouched. Include W-1625 / review W-2016 in the manual recheck list. Compare complete rehydration in Lee et al. 1992, abstract item 2 (https://doi.org/10.1016/0306-4565(92)90064-M), with near-control recovery. Evaluate other objections separately.

**Verification:** python3 -m unittest test_review_policy test_engine test_atlas. Exercise advisory accept, reject and changes requested, a missing abstract, a legacy payload, two live tickets, an ungranted non-Spark late submission, an author reclaim attempt in off mode, independent resolution, human override and reversal. Assert target status, work_reviews, task counts, nodes and downstream tests before and after each transition.

### Task 3: Measure performance and earn authority

**Files:** routing_report.py, model_policy.py, review_policy.py, test_routing_report.py

- [ ] Implement CLI commands report, sample, assess, grant and revoke using the existing database path. Add assessment rows keyed by submission and assessor with reference verdict, useful flag, evidence locator, error category and timestamp. Sample the first 30 submissions per model and task type (split reviews by target type) for Spark and matched incumbents including Astra, then a reproducible 10% plus all disputes. For T2 show assessors the task, anonymized output and primary evidence. For reviews suppress the candidate opinion and subsequent decisions. Keep targeted and random samples separate. Use blinded independent assessments as the quality reference. Operational adjudication measures resolution and delay only. Record unresolved cases separately. Use independently checked historical cases for initial qualification.
- [ ] Report claims, submissions, unique targets, resolved and unresolved advice, adjudication delay, active hours from attempt_intervals, useful results per measured hour, false accepts among blinded adverse references and false adverse decisions among blinded accepts. Show denominators and Wilson intervals. Separate missing timing, absent costs and pending decisions. Persist a nullable submission-to-attempt link at submit via handoffs.attempt_for_lease and the lease token hash. Leave unmatched historical and protocol 1 timings unknown. Aggregate intervals per attempt before joining to avoid multiplying rows. Never credit recorded opinions as accepted science.
- [ ] Operator grants and revocations are explicit, scoped and auditable. Show assessment evidence and matched incumbent scores when available. Allow initial grants based on documented independent historical assessments without incumbent scores. A grant permits adjudication for that target class and raises routing preference there. A revocation restores advisory treatment for that pilot worker. Review performance weekly during the pilot. Do not automate promotion from completion rate or a tiny sample.

**Verification:** python3 -m unittest test_routing_report test_review_policy. Verify hand-calculated rates with missing timings and multiple intervals, repeat sampling, blinded exports and grant then revoke on one target class only.

### Task 4: Exercise the rollout

**Files:** test_server.py, test_dispatch.py, ../README.md, ../../REVIEWING.md

- [ ] Exercise HTTP claim, submit, pending review, independent claim and resolution on a disposable database for both worker protocols. Confirm no duplicate effects, no advisory credit in accepted tallies, and the same behavior on restart.
- [ ] Document CLI examples and case ownership. Compare off and shadow on a recent sanitized snapshot, including availability of T2 work and qualified reviewers. Run sample and assess on historical work, grant named reviewers, then count eligible adjudicators per target and summarize zero-coverage cases by type in shadow using the actual account, family, branch, prior-opinion and capability rules. Arrange human coverage for gaps before enabling pilot and check the queue daily. Proposed initial intervention thresholds are oldest unresolved opinion over 48 hours, more than 20 pending targets, or at least three excess wrong verdicts in 30 matched blinded review pairs within one target type. Record the chosen thresholds before activation. If any threshold trips, return new assignments to off and drain existing cases through qualified or human review. Keep additive tables and prior decisions intact.
- [ ] Publish a pilot report after the first 30 independently assessed Spark reviews. Compare useful output per measured hour, adjudicator time, reference errors and end-to-end wait time with matched Astra work. Show T2 results separately by type, mark sparse comparison groups and report measured time coverage. Include unresolved cases and adjudication overhead. Keep unmeasured categories explicit. Expand only the task classes supported by the evidence.

**Verification:** python3 -m unittest discover -p 'test_*.py'. Demonstrate rollback with one open case and inspect its resolution and the next ordinary claim. No production deployment or historical verdict changes are part of writing this plan.

## Independent review

Claude Fable 5.2 at medium effort reviewed the draft without tools and returned HARDEN. This revision addresses pending authority after rollback, first grants and coverage, blinded sampling for both T2 and reviews, measurable pilot limits and module ownership. Family checks use the existing same-person rule. Different accounts using the same model family are not categorically excluded. The thresholds are proposed operating choices, not measured baselines.
