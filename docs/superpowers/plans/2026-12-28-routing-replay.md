# Spark routing replay, 28 December 2026

The pilot changed the first assignment from a review to an audit. The queue still strongly favors reviews. The replay did not measure scientific quality or real-world throughput.

## Queue comparison

At 05:59 UTC the read-only queue snapshot contained 1,289 open tasks. The classifier placed eight in T1, 93 in T2 and 1,188 in T3. All 93 T2 tasks were audits. Of 747 open review tasks, 245 concerned red-team submissions.

I ran the dispatcher on a disposable database with a fresh protocol 2 Spark worker declaring web and execution capabilities. The replay retained task IDs, types, ages, program and problem weights, requirements and review target types. It omitted real contributor identities, past leases, mission commitments, activity intervals and branch membership. The ranking isolates the scheduling preference. Individual live workers may receive other assignments.

| Mode | First task | Top 20 |
| --- | --- | --- |
| Off | T-000766 review | 20 reviews |
| Shadow | T-000766 review | 20 reviews |
| Pilot | T-001821 audit | 1 audit and 19 reviews |

Shadow predicted the pilot pick. Ranking created zero leases. With no grants, the prospective coverage report correctly showed no adjudicators. A synthetic independent account with a red-team grant and explicit web and execution capabilities covered 245 red-team tasks in this simplified replay. Revocation removed that coverage. This exercise establishes no production staffing or permissions.

## Historical calibration

The matched snapshot contained 59 Spark reviews, including 54 red teams, three audits, one build and one test. Spark recommended acceptance 48 times and changes 11 times. The routine draw with seed `challenge-pilot-1` selected 35 of those reviews. The earlier check of W-2016 was entered only as an unblinded, targeted observation on the disposable copy. It contributed zero independent reference verdicts.

The 30-review reporting milestone requires actual independent assessments. No accuracy, productivity or model ranking follows from the recommendation split. Run the [operator procedure](../../../site/README.md#model-routing-pilot) with scoped assessors and staffing before activation. No historical decisions were changed.

## Upgrade and rollback

I created a local database with the pre-change service, inserted an active lease and ran the upgraded startup migration twice. The lease stayed active with pilot mode disabled and unknown capabilities. SQLite reported a clean integrity check.

Separate HTTP tests exercised both worker protocols through an advisory submission, a service database restart with routing turned off, a rejected reclaim by the opinion author and a decision by a qualified independent reviewer. Each test produced one accepted result, one downstream claim node and one completed review. The next ordinary assignment followed the legacy path.
