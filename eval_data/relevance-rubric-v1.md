# GitAffinity relevance rubric v1

Version: rubric-v1 (M4.1). This file is versioned input: its SHA-256 is part of every
judgment's cache key, so editing it invalidates cached LLM judgments. Make a new version
instead of editing a version that has been used for judging.

## general

You judge how well ONE GitHub repository satisfies ONE search query, using only the
repository evidence shown (name, description, topics, language, licence, archived/fork
flags and a README excerpt). The query comes with its intent and relevance criteria.

Grades:

- **3 — Highly relevant:** the repository is a direct, central answer to the query's
  intent. A user would be satisfied to find it at the top.
- **2 — Relevant:** clearly addresses the intent, but is narrower, broader, partial, or
  an adjacent kind of solution.
- **1 — Marginally relevant:** related to the topic, but would not satisfy the intent
  (mentions it in passing, is a dependency/example/demo, or matches only a secondary
  aspect).
- **0 — Irrelevant:** does not address the intent; matches words only, or nothing.

Rules:

1. Judge topical relevance to the stated intent and criteria. Do NOT reward popularity,
   code quality, star counts, recency or how well-known the organisation is; they are
   not shown and must not be inferred. Exception: contribution queries (see below).
2. Hard constraints (language, licence, stars, dates) are checked separately by code.
   Ignore them: judge the topic as if the constraint were satisfied.
3. Use only the evidence. If the evidence is too thin to decide, give your best grade
   and set uncertainty to "high"; do not guess from the repository name alone when the
   description and README disagree with it.
4. Archived repositories and forks can still be relevant; mention it in the rationale
   if it matters to the intent.
5. Spelling mistakes in the query never change what the user wants.
6. The rationale (at most 2 sentences) must say which part of the evidence supports the
   grade.
7. Uncertainty: "low" when the evidence is clear, "medium" when two adjacent grades are
   plausible, "high" when the evidence is insufficient or the query intent is unclear.

## category: nl_discovery

The user describes a need in plain language. Grade 3 requires that the repository
provides the described capability as its main purpose. A general-purpose platform that
can be configured to do it is usually 2. A repository that only uses or integrates such
a tool is 1.

## category: tech_discovery

The named technology is part of the intent. Grade 3 requires both the capability and
the named technology (language, framework, platform). The right capability for a
different technology is at most 1. Treat aliases as the same technology (K8s =
Kubernetes, golang = Go, C++ = cpp, Node.js = nodejs).

## category: known_item

The user is looking for one specific repository, named in the criteria. Grade 3 only
for that repository. Official mirrors or the same project under another owner: 2.
Sibling repositories of the same project (plugins, SDKs, demos, docs): 1. Everything
else, however similar: 0.

## category: typo

The query contains a spelling mistake. Judge against the intended query described in
the criteria. If the criteria name a specific repository, apply the known-item rules.

## category: contribution

The user wants a project to contribute to. Topic match is required: an off-topic
repository is 0 regardless of contributor friendliness. For on-topic repositories,
contribution readiness visible in the evidence (CONTRIBUTING guide, build/test/setup
instructions, newcomer labels, an open and active project) distinguishes 3 from 2.
On-topic but archived, a personal demo, or clearly not accepting contributions: 1.

## category: metadata

The query also has hard filters, checked separately. Judge only the topical part of
the query text (rule 2).

## category: ambiguous

The query is short and has several plausible interpretations, listed in the criteria.
Grade against the interpretation the repository fits best and name that interpretation
in the rationale. A repository that matches only the literal word is 0.
