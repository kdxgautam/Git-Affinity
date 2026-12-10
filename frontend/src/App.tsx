import { useEffect, useRef, useState } from "react";

type Repo = {
  id: number;
  full_name: string;
  url: string;
  description: string | null;
  language: string | null;
  license: string | null;
  stars: number | null;
  forks: number | null;
  open_issues: number | null;
  topics: string[];
  pushed_at: string | null;
  score: number | null;
};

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

const LANGUAGES = ["", "Python", "TypeScript", "JavaScript", "Go", "Rust", "Java", "C++", "C"];

function timeAgo(iso: string | null): string | null {
  if (!iso) return null;
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days < 1) return "today";
  if (days < 30) return `${days}d ago`;
  if (days < 365) return `${Math.floor(days / 30)}mo ago`;
  return `${Math.floor(days / 365)}y ago`;
}

function fmt(n: number | null): string {
  if (n === null) return "–";
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}

function RepoCard({ repo, badge }: { repo: Repo; badge?: string }) {
  const [owner, name] = repo.full_name.split("/");
  const pushed = timeAgo(repo.pushed_at);
  return (
    <a className="card" href={repo.url} target="_blank" rel="noopener noreferrer">
      <div className="card-head">
        <span className="repo-name">
          <span className="owner">{owner}/</span>
          {name}
        </span>
        {badge && <span className="badge">{badge}</span>}
      </div>
      <p className="desc">{repo.description ?? "No description provided."}</p>
      {repo.topics.length > 0 && (
        <div className="topics">
          {repo.topics.slice(0, 6).map((t) => (
            <span key={t} className="topic">
              {t}
            </span>
          ))}
        </div>
      )}
      <div className="meta">
        {repo.language && <span className="lang">{repo.language}</span>}
        <span title="Stars">★ {fmt(repo.stars)}</span>
        <span title="Forks">⑂ {fmt(repo.forks)}</span>
        <span title="Open issues">◎ {fmt(repo.open_issues)}</span>
        {repo.license && <span>{repo.license}</span>}
        {pushed && <span>pushed {pushed}</span>}
      </div>
    </a>
  );
}

export default function App() {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<"hybrid" | "semantic" | "keyword">("semantic");
  const [language, setLanguage] = useState("");
  const [result, setResult] = useState<SearchResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [stats, setStats] = useState<Stats | null>(null);
  const controller = useRef<AbortController | null>(null);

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
      if (r.status === 429) throw new Error("You're searching quickly — please wait a minute.");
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
      <header className="hero">
        <div className="logo">
          <span className="mark">◆</span> GitAffinity
        </div>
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
      </header>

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
        {result?.exact_match && <RepoCard repo={result.exact_match} badge="Exact name match" />}
        {empty && <div className="notice">No matching repositories. Try different words or Keyword mode.</div>}
        <div className="grid">
          {result?.results.map((r) => <RepoCard key={r.id} repo={r} />)}
        </div>
      </main>

      <footer>
        Built with FastAPI, PostgreSQL + pgvector (Neon), Gemini Embedding 2 and React. Data from
        the GitHub REST API.
      </footer>
    </div>
  );
}
