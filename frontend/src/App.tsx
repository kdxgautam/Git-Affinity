import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import Recommend, { type Me, type SimilarRequest } from "./Recommend";
import { ErrorNotice, FETCH_HEADERS, LanguageSelect, RepoCard, Skeleton, useApi, type Repo } from "./shared";

type SearchResult = {
  query: string;
  mode: "hybrid" | "semantic" | "lexical" | "keyword";
  status: string;
  exact_match: Repo | null;
  results: Repo[];
  latency_ms: number;
};

type Stats = {
  repositories: number;
  organizations: number;
  semantic_indexed: number;
  keyword_indexed: number;
};

const EXAMPLES = [
  "voice AI agent framework",
  "detect leaked secrets before committing",
  "Rust database with a contributing guide",
  "postgres change data capture to kafka",
  "React component library for accessible UI",
];

const TABS = [
  { id: "search", label: "Search" },
  { id: "recommend", label: "Recommendations" },
] as const;
type Tab = (typeof TABS)[number]["id"];
type Mode = "semantic" | "hybrid" | "keyword";

const tabFromHash = (): Tab => (window.location.hash.startsWith("#recommend") ? "recommend" : "search");

const signinFailed = new URLSearchParams(window.location.search).get("signin") === "failed";

export default function App() {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<Mode>("semantic");
  const [language, setLanguage] = useState("");
  const [stats, setStats] = useState<Stats | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [tab, setTab] = useState<Tab>(tabFromHash);
  const [similarRequest, setSimilarRequest] = useState<SimilarRequest | null>(null);
  const search = useApi<SearchResult>();
  const tabRefs = useRef<Record<Tab, HTMLButtonElement | null>>({ search: null, recommend: null });

  useEffect(() => {
    const onHash = () => setTab(tabFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const loadMe = useCallback(() => {
    fetch("/api/me", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then(setMe)
      .catch(() => setMe(null));
  }, []);

  useEffect(() => {
    loadMe();
    fetch("/api/stats")
      .then((r) => (r.ok ? r.json() : null))
      .then(setStats)
      .catch(() => setStats(null));
  }, [loadMe]);

  function switchTab(t: Tab) {
    setTab(t);
    if (window.location.hash !== `#${t}`) window.history.pushState(null, "", `#${t}`);
  }

  function onTabKey(e: KeyboardEvent) {
    const i = TABS.findIndex((t) => t.id === tab);
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: TABS.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const t = TABS[(next + TABS.length) % TABS.length].id;
    switchTab(t);
    tabRefs.current[t]?.focus();
  }

  function showSimilar(repo: string) {
    switchTab("recommend");
    setSimilarRequest((prev) => ({ repo, n: (prev?.n ?? 0) + 1 }));
  }

  async function signOut() {
    await fetch("/auth/logout", { method: "POST", headers: FETCH_HEADERS, credentials: "same-origin" }).catch(() => null);
    loadMe();
  }

  function run(q: string, m = mode, lang = language) {
    const text = q.trim();
    if (text.length < 2) return;
    const params = new URLSearchParams({ q: text, mode: m, limit: "18" });
    if (lang) params.set("language", lang);
    void search.load(`/api/search?${params}`);
  }

  const result = search.data;
  const empty = result && result.results.length === 0 && !result.exact_match;

  return (
    <div className="page">
      <header className="topbar">
        <div className="logo">
          <span className="mark" aria-hidden="true">
            ◆
          </span>{" "}
          GitAffinity
        </div>
        <div className="tabs" role="tablist" aria-label="Sections" onKeyDown={onTabKey}>
          {TABS.map((t) => (
            <button
              key={t.id}
              ref={(el) => {
                tabRefs.current[t.id] = el;
              }}
              id={`tab-${t.id}`}
              type="button"
              role="tab"
              aria-selected={tab === t.id}
              aria-controls={`panel-${t.id}`}
              tabIndex={tab === t.id ? 0 : -1}
              onClick={() => switchTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <div className="account">
          {me?.authenticated ? (
            <>
              {me.avatar_url && <img src={me.avatar_url} alt={`Avatar of @${me.login}`} width={28} height={28} />}
              <span>@{me.login}</span>
              <button type="button" className="pill-btn" onClick={() => void signOut()}>
                Sign out
              </button>
            </>
          ) : me?.signin_available === false ? null : (
            <a className="pill-btn" href="/auth/github/login">
              Sign in with GitHub
            </a>
          )}
          {signinFailed && (
            <span className="notice small" role="status">
              Sign-in did not complete. Please try again.
            </span>
          )}
        </div>
      </header>

      <div id="panel-recommend" role="tabpanel" aria-labelledby="tab-recommend" hidden={tab !== "recommend"}>
        <Recommend similarRequest={similarRequest} me={me} active={tab === "recommend"} />
      </div>

      <div id="panel-search" role="tabpanel" aria-labelledby="tab-search" hidden={tab !== "search"}>
        <section className="hero">
          <h1>Find open-source projects worth contributing to</h1>
          <p className="sub">
            Semantic search over organisation-owned, openly licensed GitHub repositories
            {stats ? ` — ${stats.repositories.toLocaleString()} repositories from ${stats.organizations.toLocaleString()} organisations` : ""}.
          </p>
          <form
            className="search"
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              run(query);
            }}
          >
            <input
              autoFocus
              type="search"
              value={query}
              maxLength={200}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Describe what you'd like to work on…"
              aria-label="Search repositories"
            />
            <button type="submit" disabled={search.loading || query.trim().length < 2}>
              {search.loading ? "Searching…" : "Search"}
            </button>
          </form>
          <div className="controls">
            <div className="toggle" role="group" aria-label="Search mode">
              {(["semantic", "hybrid", "keyword"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  aria-pressed={mode === m}
                  onClick={() => {
                    setMode(m);
                    if (query.trim()) run(query, m);
                  }}
                >
                  {m[0].toUpperCase() + m.slice(1)}
                </button>
              ))}
            </div>
            <LanguageSelect
              value={language}
              onChange={(v) => {
                setLanguage(v);
                if (query.trim()) run(query, mode, v);
              }}
            />
          </div>
          {!result && (
            <div className="examples">
              {EXAMPLES.map((ex) => (
                <button
                  key={ex}
                  type="button"
                  onClick={() => {
                    setQuery(ex);
                    run(ex);
                  }}
                >
                  {ex}
                </button>
              ))}
            </div>
          )}
        </section>

        <main aria-busy={search.loading}>
          <div className="summary" aria-live="polite">
            {search.loading
              ? "Searching…"
              : result &&
                `${result.results.length} results · ${result.mode === "lexical" ? "keyword" : result.mode} · ${result.latency_ms} ms` +
                  (stats && result.mode === "semantic"
                    ? ` · semantic index covers ${stats.semantic_indexed.toLocaleString()} repositories`
                    : "")}
          </div>
          {search.error && <ErrorNotice message={search.error} onRetry={search.retry} />}
          {search.loading ? (
            <Skeleton />
          ) : (
            <>
              {result?.exact_match && (
                <RepoCard repo={result.exact_match} badge="Exact name match" onSimilar={showSimilar} />
              )}
              {empty && (
                <div className="notice">
                  No matching repositories. Try broader words, another language, or{" "}
                  {mode === "keyword" ? "Semantic" : "Keyword"} mode.
                </div>
              )}
              <div className="grid">
                {result?.results.map((r) => <RepoCard key={r.id} repo={r} onSimilar={showSimilar} />)}
              </div>
            </>
          )}
        </main>
      </div>

      <footer>
        Built with FastAPI, PostgreSQL + pgvector (Neon), Gemini Embedding 2 and React. Data from the GitHub REST API.
      </footer>
    </div>
  );
}
