# Historical GitHub datasets: evaluation for M1

Date: December 2026. Scope: can a bulk or historical dataset replace or supplement the
GitHub REST API as a discovery source for organisation-owned open-source repositories?

Method: official documentation pages were read and summarised below. No dataset files
were downloaded. One HTTP `HEAD` request was sent to a single GH Archive hourly file to
read its size and modification time. All source text below is paraphrased.

## Requirements a source must meet for GitAffinity

1. **Stable numeric repository and organisation ids.** Ids are our primary keys (R6.1),
   and names change when repositories are renamed or transferred.
2. **Reliable ownership.** We must be able to verify `owner.type == "Organization"` (R4.1).
3. **Eligibility fields.** We need license (SPDX), archived, disabled, fork and visibility.
4. **Freshness.** New repositories (last 90 days) must be discoverable (R3.1).
5. **Acceptable cost and terms.** The source must be usable without large downloads or
   unbounded cloud spend.

## Summary

| Source | Repo id | Org id / ownership | Eligibility fields | Freshness | Size / cost | Use for GitAffinity |
|---|---|---|---|---|---|---|
| GH Archive (hourly JSON) | yes (`repo.id`) | `org.id`/`org.login` only when the event happens in an org context | no | about 1 h lag | ~2.5 MB per hour file in the one sample checked; free over HTTP | org-seed candidate (later milestone) |
| GH Archive on BigQuery (`githubarchive`) | yes | same as above | no | updated hourly | pay per bytes scanned; 1 TiB/month free | same, if a GCP project is acceptable |
| GHTorrent | yes (its own ids + GitHub ids in raw data) | yes | partial | stopped updating around 2019 | multi-TB dumps | no |
| BigQuery `github_repos` | no (`repo_name` only) | no | license only | snapshot last updated 2022-11-27 | ~3.6 TiB logical size | no |
| Software Heritage | no GitHub ids (origins are URLs) | no | no | crawl-dependent | API rate limited (120/h anonymous, 1,200/h authenticated) | no |
| Libraries.io open data | partial (repository rows in old dumps) | partial | some | last public dump 1.6.0, January 2020 | large CSV dumps; CC BY-SA 4.0 | no |
| OSS Insight | GH Archive-derived | GH Archive-derived | no | live service shut down 2026-12-04; data published up to 2026-11-30 | Parquet export on Hugging Face | no (one-off export only) |
| ClickHouse `github_events` | GH Archive-derived (`repo_name`) | GH Archive-derived | no | documented download covers 2011 to 2020-12-06 | 75 GB download, ~200 GB on disk | no |

## Details

### GH Archive

- **What it is.** It records the public GitHub event timeline as hourly gzipped JSON
  files at `https://data.gharchive.org/YYYY-MM-DD-H.json.gz`. Archives start on
  2011-02-12. Data before 2015 comes from the deprecated Timeline API and data from 2015
  onwards from the Events API ([gharchive.org](https://www.gharchive.org/)).
- **Identifiers.** Every event carries `repo.id`, a numeric GitHub id, and `repo.name`
  in `owner/name` form. An `org` object (`org.id`, `org.login`) appears only when it
  applies to the event ([GitHub event types](https://docs.github.com/en/rest/using-the-rest-api/github-event-types)).
  `repo.name` is the name at event time, so renames show up as different names with the
  same `repo.id`.
- **Ownership reliability.** The event has no `owner.type`. When `org` is missing, we
  cannot tell whether the repository belongs to a user or whether the field was just not
  populated. Ownership would still need a REST check.
- **New repositories.** `CreateEvent` with `ref_type = "repository"` marks a newly
  created repository. Its payload carries the description and default branch, but no
  license, archived, fork or topics fields ([GitHub event types](https://docs.github.com/en/rest/using-the-rest-api/github-event-types)).
- **Freshness and completeness.** The data comes from GitHub's public Events API.
  GitHub documents that API as not real-time, with event latency between 30 seconds and
  6 hours depending on the time of day ([REST API endpoints for events](https://docs.github.com/en/rest/activity/events)).
  A `HEAD` request on `2026-12-01-15.json.gz` returned `content-length: 2479980` and a
  `last-modified` time about one hour after the archived hour ended. This is one sample,
  not a size estimate for the whole archive.
- **BigQuery.** The whole archive is also published as the `githubarchive` public dataset
  on BigQuery, with year, month and day tables, updated every hour. The `payload` column
  is a JSON string ([gharchive.org](https://www.gharchive.org/)). BigQuery on-demand
  queries are billed per TiB scanned, and the first 1 TiB each month is free
  ([BigQuery pricing](https://cloud.google.com/bigquery/pricing)). A day table holds only
  that day's events, so it is cheap to scan.
- **Licence / terms.** gharchive.org does not state an explicit data licence. The content
  is GitHub public event data, so GitHub's Terms of Service and API terms apply to how we
  use it. Confirm this before adopting the source.
- **How it could help.** Scan `CreateEvent` (`ref_type = repository`) rows that have
  `org.id` set to collect organisation ids and logins that recently created repositories.
  This includes very small and new organisations that search ranking rarely surfaces.
  Those ids would then seed the existing `org:v1:<org_github_id>` expansion partitions,
  which re-verify everything through REST.

### GHTorrent

- It mirrored the event timeline and fetched the linked REST resources into MongoDB
  (raw JSON) and MySQL (extracted tables). The project page reports about 18 TB of
  compressed JSON and more than 6.5 billion MySQL rows as of January 2020, covering much
  of the 2012–2019 activity ([GHTorrent index](https://github.com/ghtorrent/ghtorrent.org/blob/master/index.md)).
- Status: inactive. A widely used BigQuery guide notes that the GHTorrent upload has not
  been updated since June 2019 ([analyzing_github](https://github.com/fhoffa/analyzing_github)).
- Verdict: too stale for "recently created" discovery, and too large for M1.

### Google BigQuery `bigquery-public-data.github_repos`

- A snapshot of about 2.9 million open-source-licensed repositories (files, contents,
  commits, languages, licenses). Repositories are keyed by `repo_name` (`owner/name`) with
  no numeric id. The dataset description gives 2022-11-27 as its last data update
  ([Masthead summary of the dataset](https://mastheadata.com/bigquery/public-datasets/github-repos);
  original announcement: [Google Cloud blog](https://cloud.google.com/blog/topics/public-datasets/github-on-bigquery-analyze-all-the-open-source-code)).
- Inclusion depended on GitHub's license detection, so the snapshot covers only
  repositories that GitHub classified as open source ([analyzing_github](https://github.com/fhoffa/analyzing_github)).
- Verdict: stale (2022), no numeric ids, no ownership type. Not useful for M1.

### Software Heritage

- An append-only archive of source code. Origins are identified by URL, and objects are
  content-addressed by hashes. The Web API is rate limited to 120 requests per hour for
  anonymous users and 1,200 per hour for authenticated users, and the API version is not
  yet declared stable ([Software Heritage API](https://archive.softwareheritage.org/api/)).
- It holds no GitHub numeric ids, owner type, license classification or archived
  flag. Its GitHub lister enumerates origins, but it does so through the GitHub API
  itself ([swh-lister](https://github.com/SoftwareHeritage/swh-lister)).
- Verdict: useful for code preservation, not for discovery metadata.

### Libraries.io

- Its open data releases (projects, versions, dependencies, repositories) were
  published under CC BY-SA 4.0 ([Libraries.io release post](https://medium.com/libraries-io/our-second-libraries-io-open-data-release-has-arrived-703422b1ad88)).
  The most recent widely cited dump is version 1.6.0 from January 2020 on Zenodo
  ([librariesio-postgres](https://github.com/sboysel/librariesio-postgres)), and users
  have asked for newer releases ([issue #2430](https://github.com/librariesio/libraries.io/issues/2430)).
- It is package-centric: repositories appear only when linked from a package manager.
  ShareAlike terms would also apply to derived datasets.
- Verdict: stale, and its coverage is skewed towards packaged libraries. Not adopted.

### OSS Insight (TiDB) and ClickHouse GitHub events

- OSS Insight built its analytics on GH Archive plus the live Events API. The live
  service and its public API shut down on 2026-12-04. Its event history up to
  2026-11-30 and its repository metadata are being published as Parquet files on
  Hugging Face ([shutdown announcement](https://ossinsight.io/blog/ossinsight-is-shutting-down)).
- ClickHouse documents a downloadable GH Archive-derived `github_events` dataset covering
  2011 to 2020-12-06: 3.1 billion records, a 75 GB download and up to 200 GB on disk
  ([ClickHouse docs](https://clickhouse.com/docs/get-started/sample-datasets/github-events)).
  ClickHouse also runs a continuously updated public copy for demos
  ([ClickHouse demo](https://clickhouse.com/demos/explore-github-with-clickhouse-powered-real-time-analytics)).
- Both derive from GH Archive, so they have the same ownership and eligibility gaps.
  Neither adds a source of truth that GH Archive lacks.

## Recommendation for M1

**Do not adopt any historical dataset in M1. The GitHub REST API stays the only
source of truth.** None of these sources provides, in one place, numeric ids together
with verified organisation ownership, SPDX license, and archived, disabled and fork
flags at current freshness. Every candidate would still need a REST call per
repository or organisation before eligibility could be decided, so it would add a
pipeline without removing any API cost.

**Candidate for a later milestone: GH Archive as an organisation-seed source.**

- Read recent hourly files, or query `githubarchive.day.*` within the free tier, for
  `CreateEvent` rows with `payload.ref_type = 'repository'` and a non-null `org.id`.
- Keep only `(org.id, org.login, repo.id, created_at)`, de-duplicated by `org.id`.
- Feed those ids into the existing organisation expansion
  (`org:v1:<org_github_id>`). REST re-verifies ownership and eligibility, and only
  REST-verified records are stored.
- Before adoption, confirm the terms of use and measure how many seeded organisations
  have at least one eligible repository.

Sources not adopted, and why: GHTorrent (inactive since 2019), BigQuery `github_repos`
(2022 snapshot, no numeric ids), Software Heritage (no GitHub metadata, low API quota),
Libraries.io (2020 dump, package-centric, ShareAlike), OSS Insight (service shut down,
one-off export) and the ClickHouse dataset (a GH Archive derivative).

_Content from the cited sources was paraphrased for compliance with licensing
restrictions._
