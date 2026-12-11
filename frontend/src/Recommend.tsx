import { useEffect, useRef, useState } from "react";
import { LanguageSelect, RepoCard, errorMessage, type Repo } from "./shared";

type Explanation = {
  text: string;
  similar_to: { full_name: string; relation: "starred" | "owned"; similarity: number }[];
  shared_topics: string[];
  language_match: boolean;
};

type ExplainedRepo = Repo & { explanation: Explanation | null };

type Profile = {
  starred: number;
  owned: number;
  catalog_matched: number;
  external_embedded: number;
  external_skipped: number;
  complete: boolean;
  notes: string[];
};

type RecommendResult = {
  user: string | null;
  mode: "profile" | "cold_start" | "blended";
  strategy: string;
  profile: Profile | null;
  results: ExplainedRepo[];
  latency_ms: number;
};

type SimilarResult = {
  source: { full_name: string; in_catalog: boolean; description: string | null };
  results: ExplainedRepo[];
  latency_ms: number;
};

export type SimilarRequest = { repo: string; n: number };

/** Fetch JSON with abort-previous semantics and shared loading/error state. */
function useApi<T>() {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const controller = useRef<AbortController | null>(null);

  async function load(url: string) {
    controller.current?.abort();
    const ctrl = new AbortController();
    controller.current = ctrl;
    setLoading(true);
    setError(null);
    try {
      const r = await fetch(url, { signal: ctrl.signal });
      if (!r.ok) throw new Error(await errorMessage(r));
      setData((await r.json()) as T);
    } catch (e) {
      if ((e as Error).name === "AbortError") return;
      setData(null);
      setError(
        e instanceof TypeError ? "Recommendations are unavailable right now. Please try again." : (e as Error).message,
      );
    } finally {
      if (controller.current === ctrl) setLoading(false);
    }
  }

  return { data, error, loading, load, setError };
}

const csv = (s: string) =>
  s
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean)
    .join(",");

export default function Recommend({ similarRequest }: { similarRequest: SimilarRequest | null }) {
  const [user, setUser] = useState("");
  const [interests, setInterests] = useState("");
  const [languages, setLanguages] = useState("");
  const [topics, setTopics] = useState("");
  const [showInterests, setShowInterests] = useState(false);
  const [language, setLanguage] = useState("");
  const [repo, setRepo] = useState("");
  const rec = useApi<RecommendResult>();
  const sim = useApi<SimilarResult>();
  const similarRef = useRef<HTMLElement>(null);

  function runRecommend() {
    const login = user.trim().replace(/^@/, "");
    const params = new URLSearchParams();
    if (login) params.set("user", login);
    if (interests.trim()) params.set("interests", interests.trim());
    if (csv(languages)) params.set("languages", csv(languages));
    if (csv(topics)) params.set("topics", csv(topics));
    if ([...params.keys()].length === 0) {
      rec.setError("Enter a GitHub username or describe your interests.");
      return;
    }
    if (language) params.set("language", language);
    params.set("limit", "18");
    void rec.load(`/api/recommendations?${params}`);
  }

  function runSimilar(value: string, lang = language) {
    const v = value.trim();
    if (!v) return;
    setRepo(v);
    const params = new URLSearchParams({ repo: v, limit: "12" });
    if (lang) params.set("language", lang);
    void sim.load(`/api/similar?${params}`);
    similarRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  useEffect(() => {
    if (similarRequest) runSimilar(similarRequest.repo);
  }, [similarRequest]);

  const r = rec.data;
  const p = r?.profile;

  return (
    <>
      <section className="hero">
        <h1>Recommendations</h1>
        <p className="sub">
          Repositories matched to a GitHub user's stars and own projects, or to interests you describe.
        </p>
        <form
          className="search"
          onSubmit={(e) => {
            e.preventDefault();
            runRecommend();
          }}
        >
          <input
            value={user}
            maxLength={40}
            onChange={(e) => setUser(e.target.value)}
            placeholder="GitHub username, e.g. torvalds"
            aria-label="GitHub username"
          />
          <button type="submit" disabled={rec.loading}>
            {rec.loading ? "Loading…" : "Recommend"}
          </button>
        </form>
        <div className="controls">
          <button type="button" className="link-btn" onClick={() => setShowInterests((s) => !s)}>
            {showInterests ? "▾" : "▸"} Or describe your interests
          </button>
          <LanguageSelect value={language} onChange={setLanguage} />
        </div>
        {showInterests && (
          <div className="interests">
            <textarea
              value={interests}
              maxLength={300}
              rows={2}
              onChange={(e) => setInterests(e.target.value)}
              placeholder="What would you like to work on? (max 300 characters)"
              aria-label="Interests"
            />
            <input
              value={languages}
              onChange={(e) => setLanguages(e.target.value)}
              placeholder="Languages, comma-separated (e.g. Rust, Go)"
              aria-label="Languages"
            />
            <input
              value={topics}
              onChange={(e) => setTopics(e.target.value)}
              placeholder="Topics, comma-separated (e.g. databases, cli)"
              aria-label="Topics"
            />
          </div>
        )}
      </section>

      <main>
        {rec.error && <div className="notice error">{rec.error}</div>}
        {r && (
          <>
            <div className="summary">
              {r.results.length} recommendations {r.user ? `for @${r.user}` : "for your interests"}
              {p && (
                <>
                  {" "}
                  · based on {p.starred} starred and {p.owned} owned repositories ({p.catalog_matched} matched)
                </>
              )}{" "}
              · {r.latency_ms} ms
            </div>
            {r.mode === "cold_start" && (
              <div className="notice small">
                Not enough profile activity to personalise; these are based on your stated interests and popular
                repositories.
              </div>
            )}
            {p?.notes.map((n) => (
              <div key={n} className="notice small">
                {n}
              </div>
            ))}
            {r.results.length === 0 && <div className="notice">No recommendations found. Try adding interests.</div>}
            <div className="grid">
              {r.results.map((x) => (
                <RepoCard key={x.id} repo={x} explanation={x.explanation?.text} onSimilar={runSimilar} />
              ))}
            </div>
          </>
        )}

        <section className="section" ref={similarRef}>
          <h2>Similar repositories</h2>
          <form
            className="search"
            onSubmit={(e) => {
              e.preventDefault();
              runSimilar(repo);
            }}
          >
            <input
              value={repo}
              maxLength={200}
              onChange={(e) => setRepo(e.target.value)}
              placeholder="owner/name or a GitHub URL"
              aria-label="Repository"
            />
            <button type="submit" disabled={sim.loading || !repo.trim()}>
              {sim.loading ? "Loading…" : "Find similar"}
            </button>
          </form>
          {sim.error && <div className="notice error">{sim.error}</div>}
          {sim.data && (
            <>
              <div className="summary">
                Similar to {sim.data.source.full_name}
                {!sim.data.source.in_catalog && <span className="muted"> (not in our catalogue)</span>} ·{" "}
                {sim.data.results.length} results · {sim.data.latency_ms} ms
              </div>
              {sim.data.results.length === 0 && <div className="notice">No similar repositories found.</div>}
              <div className="grid">
                {sim.data.results.map((x) => (
                  <RepoCard key={x.id} repo={x} explanation={x.explanation?.text} onSimilar={runSimilar} />
                ))}
              </div>
            </>
          )}
        </section>
      </main>
    </>
  );
}
