import { useEffect, useRef, useState } from "react";
import { track } from "./analytics";
import type { Me } from "./Recommend";
import { ErrorNotice, LanguageSelect, RepoCard, Skeleton, useApi, type Repo } from "./shared";
import type { SharedRecommendations } from "./useRecommendations";

type SimilarResult = {
  source: { full_name: string; in_catalog: boolean; description: string | null };
  results: Repo[];
  note?: string | null;
  latency_ms: number;
};

type HomePreviewProps = {
  shared: SharedRecommendations;
  me: Me | null;
  signedIn: boolean;
  sessionExpired: boolean;
  active: boolean;
  homeMode: "preview" | "search" | "similar";
  similarRepo: string;
  scrollToPopular: boolean;
  onScrollToPopularHandled: () => void;
  onOpenForYou: (sectionId?: string) => void;
  onSimilar: (repo: string) => void;
  onBackHome: () => void;
};

const PREVIEW_LIMIT = 6;

export function HomePreview({
  shared,
  me,
  signedIn,
  sessionExpired,
  active,
  homeMode,
  similarRepo,
  scrollToPopular,
  onScrollToPopularHandled,
  onOpenForYou,
  onSimilar,
  onBackHome,
}: HomePreviewProps) {
  const { rec, removed, notice } = shared;
  const [simInput, setSimInput] = useState(similarRepo);
  const [simLang, setSimLang] = useState("");
  const [popLang, setPopLang] = useState("");
  const sim = useApi<SimilarResult>();
  const popular = useApi<{ results: Repo[] }>();
  const popularRef = useRef<HTMLElement>(null);
  const discoveryRef = useRef<HTMLDivElement>(null);
  const loadedSimKey = useRef<string>("");
  const loadedPopKey = useRef<string | null>(null);

  useEffect(() => {
    setSimInput(similarRepo);
  }, [similarRepo]);

  useEffect(() => {
    if (homeMode !== "similar") {
      loadedSimKey.current = "";
      return;
    }
    const clean = similarRepo.trim();
    if (!clean) {
      sim.clear();
      loadedSimKey.current = "";
      return;
    }
    const key = `${clean}|${simLang}`;
    if (loadedSimKey.current === key) return;
    loadedSimKey.current = key;
    track("similar");
    const params = new URLSearchParams({ repo: clean, limit: "12" });
    if (simLang) params.set("language", simLang);
    void sim.load(`/api/similar?${params}`);
  }, [homeMode, similarRepo, simLang, sim.load, sim.clear]);

  useEffect(() => {
    if (!active || !me || homeMode !== "preview" || signedIn) return;
    if (loadedPopKey.current === popLang) return;
    loadedPopKey.current = popLang;
    const params = new URLSearchParams({ limit: "12" });
    if (popLang) params.set("language", popLang);
    void popular.load(`/api/popular?${params}`);
  }, [active, me, homeMode, signedIn, popLang, popular.load]);

  useEffect(() => {
    if (!active || !me || homeMode !== "preview" || !scrollToPopular) return;
    const target = signedIn ? discoveryRef.current : popularRef.current;
    target?.scrollIntoView({ behavior: "smooth", block: "start" });
    onScrollToPopularHandled();
  }, [active, me, homeMode, scrollToPopular, signedIn, onScrollToPopularHandled]);

  if (homeMode === "similar") {
    return (
      <main aria-busy={sim.loading}>
        <div className="home-back-bar">
          <button type="button" className="pill-btn" onClick={onBackHome}>
            ← Back to Home
          </button>
        </div>
        <section className="section similar-panel" aria-labelledby="similar-title">
          <h2 id="similar-title">Similar repositories</h2>
          <form
            className="search similar-form"
            onSubmit={(e) => {
              e.preventDefault();
              const clean = simInput.trim();
              if (clean) onSimilar(clean);
            }}
          >
            <input
              value={simInput}
              maxLength={200}
              onChange={(e) => setSimInput(e.target.value)}
              placeholder="owner/name or a GitHub URL"
              aria-label="Repository"
            />
            <button type="submit" disabled={sim.loading || !simInput.trim()}>
              {sim.loading ? "Loading…" : "Find similar"}
            </button>
          </form>
          <div className="controls">
            <LanguageSelect value={simLang} onChange={setSimLang} />
          </div>
          {sim.error && <ErrorNotice message={sim.error} onRetry={sim.retry} />}
          {sim.loading ? (
            <Skeleton count={3} />
          ) : (
            sim.data && (
              <>
                <div className="summary" aria-live="polite">
                  Similar to {sim.data.source.full_name}
                  {!sim.data.source.in_catalog && <span className="muted"> (not in our catalogue)</span>} ·{" "}
                  {sim.data.results.length} results
                </div>
                {sim.data.note && <div className="notice small">{sim.data.note}</div>}
                {sim.data.results.length === 0 && (
                  <div className="notice">No similar repositories found. Try a different repository or language.</div>
                )}
                <div className="grid">
                  {sim.data.results.map((x) => (
                    <RepoCard key={x.id} repo={x} onSimilar={onSimilar} />
                  ))}
                </div>
              </>
            )
          )}
        </section>
      </main>
    );
  }

  if (!me) {
    return (
      <main className="home-preview">
        <section className="home-hero">
          <p role="status">Checking sign-in…</p>
        </section>
      </main>
    );
  }

  if (signedIn) {
    const r = rec.data?.user === me?.login ? rec.data : null;
    const p = r?.profile;
    const sections = r?.sections && r.sections.length > 0 ? r.sections : null;
    const sourceItems = sections ? (sections[0]?.results ?? []) : (r?.results ?? []);
    const picks = sourceItems.filter((item) => !removed.has(item.id)).slice(0, PREVIEW_LIMIT);

    return (
      <main className="home-preview" aria-busy={rec.loading}>
        <section className="home-hero" aria-labelledby="home-rec-title">
          <div className="home-hero-head">
            <div>
              <h2 id="home-rec-title">Recommended for you</h2>
              <p className="sub home-sub">
                Top picks matched to @{me?.login}’s GitHub activity and saved preferences.
              </p>
            </div>
            <div className="home-hero-actions">
              <button type="button" className="primary" onClick={() => onOpenForYou()}>
                Open full For You →
              </button>
            </div>
          </div>

          {sections && (
            <nav className="section-chips" aria-label="Jump to For You section">
              {sections.map((sec) => (
                <button
                  key={sec.id}
                  type="button"
                  className="pill-btn"
                  onClick={() => onOpenForYou(sec.id)}
                >
                  {sec.title}
                </button>
              ))}
            </nav>
          )}

          {notice && <div className="notice small info">{notice}</div>}
          {p && !p.complete && (
            <div className="notice small">
              Partial profile: only part of your repositories could be analysed, so results may be less precise.
            </div>
          )}
          {rec.error && <ErrorNotice message={rec.error} onRetry={rec.retry} />}

          {rec.loading && !r ? (
            <Skeleton count={3} />
          ) : r && picks.length === 0 ? (
            <div className="notice">
              No recommendations to preview right now. Open For You to edit your interests or refresh your profile.
            </div>
          ) : (
            picks.length > 0 && (
              <div className="grid">
                {picks.map((x, i) => (
                  <RepoCard
                    key={x.id}
                    repo={x}
                    onSimilar={onSimilar}
                    recommendationPosition={i + 1}
                    attribution={{
                      variant: r?.variant,
                      feature_snapshot: r?.feature_snapshot,
                      section: sections?.[0]?.id,
                    }}
                  />
                ))}
              </div>
            )
          )}
        </section>

        <div className="home-discovery" ref={discoveryRef}>
          <button type="button" className="pill-btn" onClick={() => onSimilar("")}>
            Find similar repositories
          </button>
        </div>
      </main>
    );
  }

  return (
    <main className="home-preview">
      <section className="home-hero home-hero-signed-out" aria-labelledby="home-cta-title">
        <div className="home-hero-head">
          <div>
            <h2 id="home-cta-title">Personalized open-source recommendations</h2>
            <p className="sub home-sub">
              Sign in with GitHub to get grounded matches based on your public repositories, interests, and learning
              goals.
            </p>
          </div>
          {me?.signin_available !== false && (
            <div className="home-hero-actions">
              <a className="primary" href="/auth/github/login">
                Sign in with GitHub
              </a>
            </div>
          )}
        </div>
        {sessionExpired && <p className="notice small">Your session has expired. Please sign in again.</p>}
        <div className="home-discovery">
          <button type="button" className="pill-btn" onClick={() => onSimilar("")}>
            Find similar repositories
          </button>
        </div>
      </section>

      <section className="section popular" ref={popularRef} aria-labelledby="popular-title">
        <div className="popular-head">
          <h2 id="popular-title">Popular in the catalogue</h2>
          <span className="badge">Not personalised</span>
        </div>
        <p className="summary">
          The most-starred repositories{popLang ? ` in ${popLang}` : ""}, the same for everyone.
        </p>
        <div className="controls">
          <LanguageSelect value={popLang} onChange={setPopLang} />
        </div>
        {popular.error && <ErrorNotice message={popular.error} onRetry={popular.retry} />}
        {popular.loading ? (
          <Skeleton count={3} />
        ) : (
          <div className="grid">
            {popular.data?.results.length === 0 && (
              <div className="notice">No popular projects found. Try another language.</div>
            )}
            {popular.data?.results.map((x) => (
              <RepoCard key={x.id} repo={x} onSimilar={onSimilar} />
            ))}
          </div>
        )}
      </section>
    </main>
  );
}
