import { useEffect, useRef, useState, type FormEvent } from "react";
import { ErrorNotice, FETCH_HEADERS, LanguageSelect, RepoCard, Skeleton, errorMessage, useApi, type Repo } from "./shared";

/** Interval and cap for polling profile enrichment progress. */
export const POLL_MS = 2000;
const POLL_LIMIT_MS = 3 * 60_000;

type Preferences = { interests: string; languages: string[]; topics: string[] };

export type Me = {
  authenticated: boolean;
  login: string | null;
  avatar_url: string | null;
  preferences: Preferences | null;
  signin_available?: boolean;
};

type Profile = {
  starred: number;
  owned: number;
  catalog_matched: number;
  external_embedded: number;
  external_reused?: number;
  external_skipped: number;
  complete: boolean;
  cached?: boolean;
  notes: string[];
};

type RecommendResult = {
  user: string | null;
  mode: "profile" | "blended" | "cold_start" | "metadata" | "empty";
  strategy: string;
  profile: Profile | null;
  status?: { state: "ready" | "enriching"; total: number; done: number };
  results: Repo[];
  latency_ms: number;
};

type EnrichStatus = { login: string; state: "queued" | "running" | "done" | "failed" | "none"; total: number; done: number; failed: number };

type SimilarResult = {
  source: { full_name: string; in_catalog: boolean; description: string | null };
  results: Repo[];
  note?: string | null;
  latency_ms: number;
};

export type SimilarRequest = { repo: string; n: number };

const list = (s: string) =>
  s
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

const MODE_NOTES: Partial<Record<RecommendResult["mode"], string>> = {
  cold_start:
    "Not enough profile activity to personalise; these are based on your stated interests and popular repositories.",
  metadata: "Initial recommendations from your languages, topics and descriptions. They will improve once your repositories are analysed.",
};

export default function Recommend({
  similarRequest,
  me,
  active,
}: {
  similarRequest: SimilarRequest | null;
  me: Me | null;
  active: boolean;
}) {
  const [user, setUser] = useState("");
  const [interests, setInterests] = useState("");
  const [languages, setLanguages] = useState("");
  const [topics, setTopics] = useState("");
  const [showInterests, setShowInterests] = useState(false);
  const [language, setLanguage] = useState("");
  const [repo, setRepo] = useState("");
  const [prefs, setPrefs] = useState({ interests: "", languages: "", topics: "" });
  const [saveMsg, setSaveMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const refreshed = useRef(false);
  const rec = useApi<RecommendResult>();
  const sim = useApi<SimilarResult>();
  const popular = useApi<{ results: Repo[] }>();
  const similarRef = useRef<HTMLElement>(null);
  const signedIn = !!me?.authenticated;

  useEffect(() => {
    const p = me?.preferences;
    setPrefs({ interests: p?.interests ?? "", languages: p?.languages.join(", ") ?? "", topics: p?.topics.join(", ") ?? "" });
  }, [me]);

  function loadRecommendations(params: URLSearchParams) {
    if (language) params.set("language", language);
    params.set("limit", "18");
    refreshed.current = false;
    setNotice(null);
    void rec.load(`/api/recommendations?${params}`);
  }

  function runRecommend() {
    const login = user.trim().replace(/^@/, "");
    const params = new URLSearchParams();
    if (login) params.set("user", login);
    if (interests.trim()) params.set("interests", interests.trim());
    if (list(languages).length) params.set("languages", list(languages).join(","));
    if (list(topics).length) params.set("topics", list(topics).join(","));
    if ([...params.keys()].length === 0) return rec.fail("Enter a GitHub username or describe your interests.");
    loadRecommendations(params);
  }

  async function savePrefs(e: FormEvent) {
    e.preventDefault();
    setSaveMsg(null);
    try {
      const r = await fetch("/api/me/preferences", {
        method: "PUT",
        credentials: "same-origin",
        headers: { ...FETCH_HEADERS, "Content-Type": "application/json" },
        body: JSON.stringify({ interests: prefs.interests.trim(), languages: list(prefs.languages), topics: list(prefs.topics) }),
      });
      if (r.status === 401) throw new Error("Your session has expired. Please sign in again.");
      if (!r.ok) throw new Error(await errorMessage(r));
      const saved = (await r.json()) as Preferences;
      setPrefs({ interests: saved.interests, languages: saved.languages.join(", "), topics: saved.topics.join(", ") });
      setSaveMsg({ ok: true, text: "Preferences saved." });
    } catch (err) {
      setSaveMsg({ ok: false, text: err instanceof TypeError ? "Could not save. Please try again." : (err as Error).message });
    }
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

  const popularKey = useRef<string | null>(null);
  useEffect(() => {
    if (!active || popularKey.current === language) return;
    popularKey.current = language;
    const params = new URLSearchParams({ limit: "12" });
    if (language) params.set("language", language);
    void popular.load(`/api/popular?${params}`);
  }, [active, language, popular.load]);

  // Poll enrichment progress while the profile is being analysed; refresh once when it finishes.
  useEffect(() => {
    const data = rec.data;
    const login = data?.user;
    if (rec.loading || !login || data.status?.state !== "enriching" || refreshed.current) {
      setProgress(null);
      return;
    }
    setProgress({ done: data.status.done, total: data.status.total });
    const ctrl = new AbortController();
    const started = Date.now();
    let timer = 0;
    const tick = async () => {
      try {
        const r = await fetch(`/api/recommendations/status?user=${encodeURIComponent(login)}`, { signal: ctrl.signal });
        if (!r.ok) throw new Error(String(r.status));
        const s = (await r.json()) as EnrichStatus;
        setProgress({ done: s.done, total: s.total });
        if (s.state === "done" || (s.total > 0 && s.done >= s.total)) {
          refreshed.current = true;
          if (await rec.refresh()) setNotice("Updated with your full profile.");
        } else if (s.state === "failed") {
          setNotice("We couldn't finish analysing your repositories, so these results may be less precise.");
        } else if (s.state !== "none" && Date.now() - started < POLL_LIMIT_MS) {
          timer = window.setTimeout(tick, POLL_MS);
          return;
        }
      } catch (e) {
        if ((e as Error).name === "AbortError") return;
      }
      setProgress(null);
    };
    timer = window.setTimeout(tick, POLL_MS);
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
  }, [rec.data, rec.loading, rec.refresh]);

  const r = rec.data;
  const p = r?.profile;

  return (
    <>
      <section className="hero">
        <h1>Recommendations</h1>
        <p className="sub">
          Repositories matched to a GitHub user's stars and own projects, or to interests you describe.
        </p>

        {signedIn && (
          <section className="mine" aria-labelledby="mine-title">
            <h2 id="mine-title">Recommendations for you (@{me?.login})</h2>
            <button
              type="button"
              className="primary"
              disabled={rec.loading}
              onClick={() => loadRecommendations(new URLSearchParams())}
            >
              Get my recommendations
            </button>
            <form className="interests" onSubmit={(e) => void savePrefs(e)}>
              <h3>Your interests</h3>
              <label htmlFor="pref-interests">Your interests</label>
              <textarea
                id="pref-interests"
                value={prefs.interests}
                maxLength={300}
                rows={2}
                onChange={(e) => setPrefs({ ...prefs, interests: e.target.value })}
                placeholder="What would you like to work on? (max 300 characters)"
              />
              <label htmlFor="pref-languages">Your languages (comma-separated)</label>
              <input id="pref-languages" value={prefs.languages} onChange={(e) => setPrefs({ ...prefs, languages: e.target.value })} placeholder="Rust, Go" />
              <label htmlFor="pref-topics">Your topics (comma-separated)</label>
              <input id="pref-topics" value={prefs.topics} onChange={(e) => setPrefs({ ...prefs, topics: e.target.value })} placeholder="databases, cli" />
              <div className="row">
                <button type="submit" className="pill-btn">
                  Save
                </button>
                <span role="status" className={saveMsg && !saveMsg.ok ? "err-text" : "ok-text"}>
                  {saveMsg?.text}
                </span>
              </div>
            </form>
            <h3>Or look up another GitHub user</h3>
          </section>
        )}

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
          <button
            type="button"
            className="link-btn"
            aria-expanded={showInterests}
            aria-controls="adhoc-interests"
            onClick={() => setShowInterests((s) => !s)}
          >
            <span aria-hidden="true">{showInterests ? "▾" : "▸"}</span> Or describe your interests
          </button>
          <LanguageSelect value={language} onChange={setLanguage} />
        </div>
        {showInterests && (
          <div className="interests" id="adhoc-interests">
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

      <main aria-busy={rec.loading}>
        <div className="summary" aria-live="polite">
          {rec.loading
            ? "Loading recommendations…"
            : r &&
              `${r.results.length} recommendations ${r.user ? `for @${r.user}` : "for your interests"}` +
                (p ? ` · based on ${p.starred} starred and ${p.owned} owned repositories (${p.catalog_matched} matched)` : "") +
                ` · ${r.latency_ms} ms`}
        </div>
        {progress && (
          <div className="notice small progress" role="status">
            <span className="spinner" aria-hidden="true" />
            Analysing your repositories: {progress.done}/{progress.total}
            <progress value={progress.done} max={Math.max(progress.total, 1)} aria-hidden="true" />
          </div>
        )}
        {rec.error && <ErrorNotice message={rec.error} onRetry={rec.error.startsWith("Enter") ? undefined : rec.retry} />}
        {rec.loading ? (
          <Skeleton />
        ) : (
          r && (
            <>
              {notice && <div className="notice small info">{notice}</div>}
              {MODE_NOTES[r.mode] && <div className="notice small">{MODE_NOTES[r.mode]}</div>}
              {p && !p.complete && (
                <div className="notice small">
                  Partial profile: only part of this user's repositories could be analysed, so results may be less precise.
                </div>
              )}
              {p?.notes.map((n) => (
                <div key={n} className="notice small">
                  {n}
                </div>
              ))}
              {r.results.length === 0 && (
                <div className="notice">
                  No recommendations found. Try describing your interests or adding languages and topics.
                </div>
              )}
              <div className="grid">
                {r.results.map((x) => (
                  <RepoCard key={x.id} repo={x} onSimilar={runSimilar} />
                ))}
              </div>
            </>
          )
        )}

        <section className="section" ref={similarRef} aria-labelledby="similar-title" aria-busy={sim.loading}>
          <h2 id="similar-title">Similar repositories</h2>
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
          {sim.error && <ErrorNotice message={sim.error} onRetry={sim.retry} />}
          {sim.loading ? (
            <Skeleton count={3} />
          ) : (
            sim.data && (
              <>
                <div className="summary" aria-live="polite">
                  Similar to {sim.data.source.full_name}
                  {!sim.data.source.in_catalog && <span className="muted"> (not in our catalogue)</span>} ·{" "}
                  {sim.data.results.length} results · {sim.data.latency_ms} ms
                </div>
                {sim.data.note && <div className="notice small">{sim.data.note}</div>}
                {sim.data.results.length === 0 && (
                  <div className="notice">No similar repositories found. Try a different repository or language.</div>
                )}
                <div className="grid">
                  {sim.data.results.map((x) => (
                    <RepoCard key={x.id} repo={x} onSimilar={runSimilar} />
                  ))}
                </div>
              </>
            )
          )}
        </section>

        <details className="section popular" open>
          <summary>
            <h2>Popular in the catalogue</h2>
            <span className="badge">Not personalised</span>
          </summary>
          <p className="summary">The most-starred repositories{language ? ` in ${language}` : ""}, the same for everyone.</p>
          {popular.error && <ErrorNotice message={popular.error} onRetry={popular.retry} />}
          {popular.loading ? (
            <Skeleton count={3} />
          ) : (
            <div className="grid">
              {popular.data?.results.map((x) => (
                <RepoCard key={x.id} repo={x} onSimilar={runSimilar} />
              ))}
            </div>
          )}
        </details>
      </main>
    </>
  );
}
