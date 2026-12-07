# M1 dataset audit: distribution and discovery bias

Date: 2026-12-07. Scope: the 1,297 eligible repositories stored on Neon after M1
(1,759 stored rows, 773 organisations, 6 runs, 1,549 GitHub requests). All figures come
from read-only SQL against the catalogue and its `sync_state` checkpoints, run after the
last ingestion. No rows were changed or deleted. The figures describe this sample only,
not GitHub as a whole.

## 1. Summary

- **Recency bias:** 69.6% of eligible repositories were created in the last 90 days, and
  58.3% have zero stars. Half the catalogue (648 repositories) is both. The discovery
  planner causes most of this, not the eligibility policy. 94% of the search results the
  runs saw came from last-90-day windows.
- **Organisation-expansion bias:** organisation expansion produced 54.9% of eligible
  repositories from only 74 organisations. The top 25 organisations hold 43.9% of the
  catalogue. A few of them are bulk-created organisations with dozens of near-empty
  repositories created on the same day.
- **Domain imbalance:** the domain mix is uneven and cannot be measured exactly, because
  M1 does not record which partition or domain found each repository.
- **Recommendation:** keep every row. Add discovery provenance and quality flags,
  rebalance the planner and expansion limits, and stratify the M2 search evaluation by
  these dimensions. Defer Stage 4 until then, so growth doesn't amplify the bias.

## 2. Distributions

### Stars

| Stars | Eligible | Share |
|---|---|---|
| 0 | 756 | 58.3% |
| 1–9 | 352 | 27.1% |
| 10–99 | 114 | 8.8% |
| 100–999 | 59 | 4.5% |
| ≥1,000 | 16 | 1.2% |

Stars by ingestion source:

| Source | Eligible | Zero stars | Median stars | ≥100 stars |
|---|---|---|---|---|
| search | 671 | 449 (66.9%) | 0 | 14 |
| org_repos (expansion) | 626 | 307 (49.0%) | 1 | 61 |

### Repository age and activity

| Created | Eligible | Share |
|---|---|---|
| ≤ 90 days | 903 | 69.6% |
| 90 days – 1 year | 176 | 13.6% |
| 1 – 3 years | 63 | 4.9% |
| 3 – 5 years | 63 | 4.9% |
| > 5 years | 92 | 7.1% |

| Source | Created ≤ 90 d | ≤ 30 d | ≤ 7 d | Older than 1 year |
|---|---|---|---|---|
| search | 623 (92.8%) | 231 | 66 | 25 |
| org_repos | 280 (44.7%) | 158 | 71 | 193 |

Last push: 992 (76.5%) within 30 days, 203 within 30–90 days, 76 within 90 days to
1 year, 26 older than 1 year. Activity is high mostly because the repositories are new.

### Language

| Language | Search | Expansion | Total |
|---|---|---|---|
| TypeScript | 187 | 86 | 273 |
| Go | 193 | 46 | 239 |
| Python | 26 | 155 | 181 |
| Rust | 76 | 97 | 173 |
| JavaScript | 124 | 47 | 171 |
| Java | 49 | 29 | 78 |
| C++ | 13 | 25 | 38 |
| C | 2 | 6 | 8 |
| Other or unknown | 1 | 135 | 136 |

Search covered the 8 target languages unevenly. Only 4 Python and 3 C search partitions
were fetched, which is why only 26 Python repositories came from search. Expansion adds
repositories in other languages, which is expected because organisations aren't
single-language.

### Domain

Domain is not stored per repository (see R1). As a proxy, I matched repository topics
against each domain's configured topics (a repository can match several):
software-engineering 191, cybersecurity 130, databases 116, artificial-intelligence 107,
developer-tools 79, data-engineering 74, infrastructure 44, devops 36, frontend 33,
backend 30, machine-learning 9. 648 repositories (50%) match no domain topic. This is
mostly expansion output, whose repositories were never selected by a domain query.

The search partitions actually fetched were skewed by validation runs:
data-engineering 21 and cybersecurity 7 come from the targeted `--domain` interrupt
tests, while every other domain had only 1–2 partitions. The domain mix of the
catalogue is therefore an artefact of how M1 was validated, not of the planner's
intended mix.

### Organisation

- 591 organisations have eligible repositories. 508 of them have exactly one.
- Concentration: the top 10 organisations hold 308 repositories (23.7%) and the top 25
  hold 569 (43.9%).
- The 74 expanded organisations account for 712 eligible repositories (54.9%). Of these,
  354 have zero stars and 354 were created within 90 days.
- Organisation age can't be audited: only 74 of 591 organisations (the expanded ones)
  have `GET /orgs/{org}` details, so 517 have no creation date.

## 3. Why there are so many zero-star and new repositories

1. **Planner ordering.**
   - `plan_search_partitions` serves windows in the pattern last-90-days, historical,
     last-365-days, historical, and the first round is all last-90-day windows.
   - The runs fetched 43 search partitions: 27 recent (≤ 90 d), 5 from the last 365
     days, and 11 historical.
   - Recent windows are dense; historical one-year windows for a topic and language are
     sparse. The 27 recent partitions returned 5,938 items (94.4% of all search items),
     the 11 historical ones only 101.
2. **Splitting amplifies recency.**
   - All 7 split partitions were recent windows with more than 1,000 results.
   - Their children are pushed to the front of the queue (`appendleft`), so they are
     processed before older partitions.
3. **`sort=updated`** is used in half the partitions, which favours recently active
   repositories.
4. **No star or age threshold, by design.** The brief excludes star, contributor, age and
   activity thresholds, so nothing removes new or unstarred repositories. That is
   correct for eligibility; the issue is the sampling, not the policy.
5. **Bulk-created organisations.**
   - 16 organisation-day bursts (5 or more zero-star eligible repositories created on
     the same day in one organisation) account for 135 repositories (10.4%).
   - Examples: `lhg-plugs`, 30 repositories all created 2026-10-10 with 5 stars in
     total; `spelaion-dev`, 29 in 7 days with 7 stars; `kosa8ai`, 27 in 10 days with
     1 star.
   - Organisation expansion lists up to 30 repositories each, so one such organisation
     adds up to 30 rows.

### Are zero-star repositories low quality?

Not necessarily. They should be ranked, not removed.

- Zero-star repositories have a median README of 5,143 characters, against 6,823 for
  starred ones. Only 22 of 756 lack a description.
- 300 of the 903 new repositories already have forks or open issues.
- 207 zero-star repositories were last pushed within a day of creation. These are
  likely scaffolds or one-off uploads, and are a useful low-quality signal.

### Duplicate content

- 2 `content_hash` groups (13 rows) and 4 README-prefix groups (18 rows). The largest is
  the AWS CDK README, shared by 8 repositories across 2 organisations.
- These are not duplicate records (the ids differ), but search results should collapse
  them.

## 4. Bias verification

| Hypothesis | Verdict | Evidence |
|---|---|---|
| Discovery queries introduce recency bias | **Confirmed** | 92.8% of search-sourced eligible repositories are ≤ 90 days old, against 44.7% from expansion. 94.4% of search items came from recent windows. |
| Organisation expansion introduces concentration bias | **Confirmed** | 74 organisations give 54.9% of the catalogue. The top 25 give 43.9%. Bulk-created organisations are fully expanded up to the 30-repository cap. |
| Expansion counteracts recency or popularity bias | **Partly** | Expansion repositories are older (193 older than 1 year, against 25 from search) and more starred (median 1, against 0). |
| Eligibility policy causes the zero-star share | **Rejected** | The policy has no popularity terms. Zero-star repositories are a property of the sample. |
| Domain mix reflects the planner | **Not verifiable** | No per-repository provenance. Validation runs dominated the fetched domains. |

## 5. Recommendations (no deletions)

| # | Recommendation | Why | When |
|---|---|---|---|
| R1 | Record discovery provenance: a `repository_discoveries(repository_id, partition_key, run_id, observed_at)` table, written in the same `persist_batch` transaction | Exact domain, window and source attribution, and measurable bias | Before Stage 4 (small additive migration) |
| R2 | Rebalance the planner: tier quotas (for example at most 1/3 recent windows per run), breadth-first split children (enqueue at the back, capped per run), and guaranteed coverage of every domain × language before a second round | Removes most of the recency skew at the source | Before Stage 4 |
| R3 | Bound expansion: lower `INGEST_MAX_REPOS_PER_ORG` to 10, and expand an organisation only after 2 or more eligible search hits, or rank expansion candidates by diversity | Limits concentration and bulk-created organisations | Before Stage 4 |
| R4 | Fetch `/orgs/{org}` details for all stored organisations (about 517 requests, within a normal budget) | Enables organisation-age and organisation-size signals | Before or with M2 |
| R5 | Compute quality flags as columns or a view, not filters: `bulk_created_burst`, `shared_content_hash`, `pushed_within_1d_of_creation` | Ranking and evaluation signals; keeps every row | M2 |
| R6 | Stratify the M2 search evaluation by star bucket, age bucket, source, language and organisation (cap 2 results per organisation per query in judged sets) | So metrics don't just reflect new, zero-star repositories | M2 spec |
| R7 | Collapse shared `content_hash` in search results | Avoids returning the same project several times | M2 |
| R8 | Defer Stage 4 until R1–R3 are in place | Growth with the current planner would amplify both biases | Now |

No repositories were deleted or re-labelled. All 1,297 eligible repositories still
satisfy the hard eligibility rules (0 violations, checked in the M1 report).

## 6. Reproduction

The audit queries were run read-only against `DATABASE_DIRECT_URL`. The core queries:

```sql
-- stars and age by source
SELECT ingestion_source,
       count(*) FILTER (WHERE stargazers_count = 0)                        AS zero_star,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY stargazers_count)       AS median_stars,
       count(*) FILTER (WHERE github_created_at > now() - interval '90 days') AS new_90d
FROM repositories WHERE eligibility_status = 'eligible' GROUP BY 1;

-- organisation concentration
WITH c AS (SELECT organization_id, count(*) n FROM repositories
           WHERE eligibility_status = 'eligible' GROUP BY 1 ORDER BY 2 DESC)
SELECT count(*), (SELECT sum(n) FROM (SELECT n FROM c LIMIT 25) x) AS top25 FROM c;

-- same-day creation bursts of zero-star repositories
SELECT count(*), sum(n) FROM (
  SELECT organization_id, github_created_at::date, count(*) n FROM repositories
  WHERE eligibility_status = 'eligible' AND stargazers_count = 0
  GROUP BY 1, 2 HAVING count(*) >= 5) x;
```

Search-partition tiers were computed from the `sync_state.partition_key` creation
window and `checkpoint.pages_completed` / `checkpoint.items_seen`.
