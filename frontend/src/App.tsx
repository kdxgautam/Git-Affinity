import { useEffect, useRef, useState } from "react";
import Recommend, { type SimilarRequest } from "./Recommend";
import { LANGUAGES, RATE_LIMIT_MESSAGE, RepoCard, type Repo } from "./shared";

type SearchResult = {
  query: string;
  mode: "hybrid" | "semantic" | "lexical";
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

type Tab = "search" | "recommend";

const tabFromHash = (): Tab => (window.location.hash.startsWith("#recommend") ? "recommend" : "search");

export default function App() {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<"hybrid" | "semantic" | "keyword">("semantic");
  const [language, setLanguage] = useState("");
  const [result, setResult] = useState<SearchResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [stats, setStats] = useState<Stats | null>(null);
  const controller = useRef<AbortController | null>(null);
  const [tab, setTab] = useState<Tab>(tabFromHash);
  const [similarRequest, setSimilarRequest] = useState<SimilarRequest | null>(null);

  useEffect(() => {
    const onHash = () => setTab(tabFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  function switchTab(t: Tab) {
    setTab(t);
    if (window.location.hash !== `#${t}`) window.history.pushState(null, "", `#${t}`);
  }

  function showSimilar(repo: string) {
    switchTab("recommend");
    setSimilarRequest((prev) => ({ repo, n: (prev?.n ?? 0) + 1 }));
  }

  useEffect(() => {
    fetch("/api/stats")
      .then((r) => (r.ok ? r.json() : null))
      .then(setStats)
      .catch(() => setStats(null));
  }, []);

  async function run(q: string, m = mode, lang = language) {
    const text = q.trim();
    if (text.length < 2) return;
    controller.current?.abort();
    const ctrl = new AbortController();
    controller.current = ctrl;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ q: text, mode: m, limit: "18" });
      if (lang) params.set("language", lang);
      const r = await fetch(`/api/search?${params}`, { signal: ctrl.signal });
      if (r.status === 429) throw new Error(RATE_LIMIT_MESSAGE);
      if (!r.ok) throw new Error("Search is unavailable right now. Please try again.");
      setResult((await r.json()) as SearchResult);
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    } finally {
      if (controller.current === ctrl) setLoading(false);
    }
  }

  const empty = result && result.results.length === 0 && !result.exact_match;

  return (
    <div className="page">
      <header className="topbar">
        <div className="logo">
          <span className="mark">◆</span> GitAffinity
        </div>
        <nav className="toggle tabs" aria-label="Sections">
          {(["search", "recommend"] as const).map((t) => (
            <button key={t} type="button" className={tab === t ? "active" : ""} onClick={() => switchTab(t)}>
              {t === "search" ? "Search" : "Recommendations"}
            </button>
          ))}
        </nav>
      </header>

      <div hidden={tab !== "recommend"}>
        <Recommend similarRequest={similarRequest} />
      </div>

      <div hidden={tab !== "search"}>
        <section className="hero">
          <h1>Find open-source projects worth contributing to</h1>
          <p className="sub">
            Semantic search over organisation-owned, openly licensed GitHub repositories
            {stats ? ` — ${stats.repositories.toLocaleString()} repositories from ${stats.organizations.toLocaleString()} organisations` : ""}.
          </p>
          <form
            className="search"
            onSubmit={(e) => {
              e.preventDefault();
              void run(query);
            }}
          >
            <input
              autoFocus
              value={query}
              maxLength={200}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Describe what you'd like to work on…"
              aria-label="Search repositories"
            />
            <button type="submit" disabled={loading || query.trim().length < 2}>
              {loading ? "Searching…" : "Search"}
            </button>
          </form>
          <div className="controls">
            <div className="toggle" role="group" aria-label="Search mode">
              {(["semantic", "hybrid", "keyword"] as const).map((m) => (
                <button
                  key={m}
                  className={mode === m ? "active" : ""}
                  onClick={() => {
                    setMode(m);
                    if (query.trim()) void run(query, m);
                  }}
                  type="button"
                >
                  {m === "hybrid" ? "Hybrid" : m === "semantic" ? "Semantic" : "Keyword"}
                </button>
              ))}
            </div>
            <select
              value={language}
              onChange={(e) => {
                setLanguage(e.target.value);
                if (query.trim()) void run(query, mode, e.target.value);
              }}
              aria-label="Language filter"
            >
              {LANGUAGES.map((l) => (
                <option key={l} value={l}>
                  {l || "Any language"}
                </option>
              ))}
            </select>
          </div>
          {!result && (
            <div className="examples">
              {EXAMPLES.map((ex) => (
                <button
                  key={ex}
                  type="button"
                  onClick={() => {
                    setQuery(ex);
                    void run(ex);
                  }}
                >
                  {ex}
                </button>
              ))}
            </div>
          )}
        </section>

        <main>
          {error && <div className="notice error">{error}</div>}
          {result && (
            <div className="summary">
              {result.results.length} results · {result.mode === "lexical" ? "keyword" : result.mode} ·{" "}
              {result.latency_ms} ms
              {stats && result.mode === "semantic" && (
                <span className="muted">
                  {" "}
                  · semantic index covers {stats.semantic_indexed.toLocaleString()} repositories
                </span>
              )}
            </div>
          )}
          {result?.exact_match && (
            <RepoCard repo={result.exact_match} badge="Exact name match" onSimilar={showSimilar} />
          )}
          {empty && <div className="notice">No matching repositories. Try different words or Keyword mode.</div>}
          <div className="grid">
            {result?.results.map((r) => <RepoCard key={r.id} repo={r} onSimilar={showSimilar} />)}
          </div>
        </main>
      </div>

      <footer>
        Built with FastAPI, PostgreSQL + pgvector (Neon), Gemini Embedding 2 and React. Data from
        the GitHub REST API.
      </footer>
    </div>
  );
}
