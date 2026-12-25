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
const POPULAR_LANG_CHIPS = [
  { label: "All", value: "" },
  { label: "Python", value: "Python" },
  { label: "Rust", value: "Rust" },
  { label: "TypeScript", value: "TypeScript" },
  { label: "Go", value: "Go" },
  { label: "JavaScript", value: "JavaScript" },
];

export function HomePreview({
  shared,
  me,
  signedIn,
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
  const recSectionRef = useRef<HTMLElement>(null);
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
    const target = signedIn ? recSectionRef.current : popularRef.current;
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
    return <main className="home-preview" />;
  }

  if (signedIn) {
    const r = rec.data?.user === me.login ? rec.data : null;
    const p = r?.profile;
    const sections = r?.sections && r.sections.length > 0 ? r.sections : null;
    const primarySec = sections?.find((s) => s.id === "recommended") ?? sections?.[0];
    const sourceItems = primarySec ? primarySec.results : (r?.results ?? []);
    const picks = sourceItems.filter((item) => !removed.has(item.id)).slice(0, PREVIEW_LIMIT);

    return (
      <main className="home-preview" aria-busy={rec.loading}>
        <section className="gallery-section" ref={recSectionRef} aria-labelledby="home-rec-title">
          <div className="gallery-bar">
            <h2 id="home-rec-title" className="gallery-heading">
              Recommended for you
            </h2>
            {sections && (
              <nav className="category-strip" aria-label="Jump to For You section">
                {sections.map((sec) => (
                  <button
                    key={sec.id}
                    type="button"
                    className="cat-pill"
                    onClick={() => onOpenForYou(sec.id)}
                  >
                    {sec.title}
                  </button>
                ))}
              </nav>
            )}
          </div>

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
                      section: primarySec?.id,
                    }}
                  />
                ))}
              </div>
            )
          )}
        </section>
      </main>
    );
  }

  return (
    <main className="home-preview" aria-busy={popular.loading}>
      <section className="gallery-section popular" ref={popularRef} aria-labelledby="popular-title">
        <div className="gallery-bar popular-bar">
          <div className="popular-head">
            <h2 id="popular-title" className="gallery-heading">
              Popular in the catalogue
            </h2>
            <span className="badge">Not personalised</span>
          </div>
          <div className="popular-filters">
            <div className="category-strip" role="group" aria-label="Popular languages">
              {POPULAR_LANG_CHIPS.map((c) => (
                <button
                  key={c.label}
                  type="button"
                  className={popLang === c.value ? "cat-pill active" : "cat-pill"}
                  aria-pressed={popLang === c.value}
                  onClick={() => setPopLang(c.value)}
                >
                  {c.label}
                </button>
              ))}
            </div>
            <LanguageSelect value={popLang} onChange={setPopLang} />
          </div>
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
