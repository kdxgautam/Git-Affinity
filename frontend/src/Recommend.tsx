import { track } from "./analytics";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import DeveloperProfilePanel, {
  undoFeedbackRequest,
  type DeveloperProfile,
  type EditablePrefs,
  type SavedFeedbackItem,
} from "./DeveloperProfilePanel";
import {
  ErrorNotice,
  FETCH_HEADERS,
  LanguageSelect,
  RepoCard,
  Skeleton,
  timeAgo,
  errorMessage,
  useApi,
  type Repo,
} from "./shared";

/** Interval and cap for polling profile enrichment progress. */
export const POLL_MS = 2000;
const POLL_LIMIT_MS = 3 * 60_000;

type Preferences = EditablePrefs;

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

type RecSection = {
  id: string;
  title: string;
  subtitle: string;
  results: Repo[];
  fallback_note?: string | null;
};

type RecommendResult = {
  activity_fetched_at?: string;
  user: string | null;
  mode: "profile" | "blended" | "cold_start" | "metadata" | "empty";
  strategy: string | null;
  variant?: string | null;
  feature_snapshot?: string | null;
  eligibility_policy?: string | null;
  contrib_policy_version?: string | null;
  feedback_rerank_active?: boolean;
  profile: Profile | null;
  status?: { state: "ready" | "enriching"; total: number; done: number };
  results: Repo[];
  sections?: RecSection[] | null;
  latency_ms: number;
};

type ProfileApiResponse = {
  login: string;
  mode_flag: string;
  enabled?: boolean;
  profile: DeveloperProfile | null;
};

type EnrichStatus = {
  login: string;
  state: "queued" | "running" | "done" | "failed" | "none";
  total: number;
  done: number;
  failed: number;
};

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
  cold_start: "These matches use your interests. Open Edit interests to refine them.",
  metadata: "These matches use the languages, topics and descriptions in your GitHub activity.",
};

function RecommendationFeedback({
  repo,
  position,
  mode,
  strategy,
  onRemove,
  onSaved,
  onExpired,
}: {
  repo: Repo;
  position: number;
  mode: string;
  strategy: string | null;
  onRemove: (card: HTMLElement | null) => void;
  onSaved: (action: "interested" | "not_interested" | "hide" | null) => void;
  onExpired: () => void;
}) {
  const group = useRef<HTMLDivElement>(null);
  const [pending, setPending] = useState(false);
  const [interested, setInterested] = useState(repo.feedback_action === "interested");
  const [error, setError] = useState("");

  useEffect(() => {
    setInterested(repo.feedback_action === "interested");
  }, [repo.feedback_action]);

  async function send(action: "interested" | "not_interested" | "hide") {
    setPending(true);
    setError("");
    try {
      const response = await fetch("/api/recommendations/feedback", {
        method: "POST",
        headers: { ...FETCH_HEADERS, "Content-Type": "application/json" },
        body: JSON.stringify({ action, position, mode, strategy, repository_id: repo.id }),
      });
      if (response.status === 401) onExpired();
      else if (!response.ok) setError(await errorMessage(response));
      else if (action === "interested") {
        setInterested(true);
        onSaved("interested");
      } else {
        onSaved(action);
        onRemove(group.current?.closest("article") ?? null);
      }
    } catch {
      setError("Could not save your choice. Please try again.");
    } finally {
      setPending(false);
    }
  }

  async function undoInterested() {
    setPending(true);
    setError("");
    const err = await undoFeedbackRequest(repo.id);
    if (err === "UNAUTH") onExpired();
    else if (err) setError(err);
    else {
      setInterested(false);
      onSaved(null);
    }
    setPending(false);
  }

  return (
    <div className="rec-feedback" ref={group} role="group" aria-label={`Feedback for ${repo.full_name}`}>
      <button
        type="button"
        disabled={pending}
        aria-pressed={interested}
        className={interested ? "saved" : ""}
        onClick={() => void (interested ? undoInterested() : send("interested"))}
      >
        {interested ? "✓ Interested" : "Interested"}
      </button>
      <button type="button" disabled={pending} onClick={() => void send("not_interested")}>
        Not interested
      </button>
      <button type="button" disabled={pending} onClick={() => void send("hide")}>
        Hide<span className="sr-only"> repository</span>
      </button>
      {error && (
        <span role="alert" className="err-text">
          {error}
        </span>
      )}
    </div>
  );
}

export default function Recommend({
  onSimilar,
  sessionExpired,
  onExpired,
  me,
  active,
}: {
  onSimilar: (repo: string) => void;
  sessionExpired: boolean;
  onExpired: () => void;
  me: Me | null;
  active: boolean;
}) {
  const [language, setLanguage] = useState("");
  const [removed, setRemoved] = useState<Set<number>>(new Set());
  const feedbackStatus = useRef<HTMLDivElement>(null);
  const [feedbackNote, setFeedbackNote] = useState("");
  const [lastRemoved, setLastRemoved] = useState<{ id: number; fullName: string } | null>(null);
  const [undoPending, setUndoPending] = useState(false);
  const [prefs, setPrefs] = useState({
    interests: "",
    languages: "",
    topics: "",
    learning_goals: "",
    declared_skills: "",
    dismissed_topics: "",
    added_interests: "",
  });
  const [saveMsg, setSaveMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [profileRefreshing, setProfileRefreshing] = useState(false);
  const [feedbackItems, setFeedbackItems] = useState<SavedFeedbackItem[]>([]);
  const refreshed = useRef(false);
  const loadedLogin = useRef<string | null>(null);
  const rec = useApi<RecommendResult>(onExpired);
  const devProf = useApi<ProfileApiResponse>(onExpired);
  const signedIn = !!me?.authenticated && !sessionExpired;
  const profileEnabled =
    Boolean(devProf.data?.profile) &&
    devProf.data?.mode_flag !== "off" &&
    devProf.data?.enabled !== false;

  const syncPrefsState = useCallback((p: Partial<Preferences> | null | undefined) => {
    setPrefs({
      interests: p?.interests ?? "",
      languages: (p?.languages ?? []).join(", "),
      topics: (p?.topics ?? []).join(", "),
      learning_goals: (p?.learning_goals ?? []).join(", "),
      declared_skills: (p?.declared_skills ?? []).join(", "),
      dismissed_topics: (p?.dismissed_topics ?? []).join(", "),
      added_interests: (p?.added_interests ?? []).join(", "),
    });
  }, []);

  useEffect(() => {
    syncPrefsState(me?.preferences);
  }, [me, syncPrefsState]);

  const loadFeedbackItems = useCallback(async () => {
    try {
      const r = await fetch("/api/me/feedback", { credentials: "same-origin" });
      if (r.ok) {
        const body = (await r.json()) as { items?: SavedFeedbackItem[] };
        setFeedbackItems(body.items ?? []);
      }
    } catch {
      /* optional panel */
    }
  }, []);

  function recommendationUrl(lang: string, enrich = true) {
    const params = new URLSearchParams();
    if (lang) params.set("language", lang);
    params.set("limit", "18");
    if (!enrich) params.set("enrich", "false");
    return "/api/recommendations?" + params;
  }

  function loadRecommendations(lang = language) {
    refreshed.current = false;
    setNotice(null);
    void rec.load(recommendationUrl(lang));
  }

  const loadProfile = useCallback(() => {
    void devProf.load("/api/me/profile", true);
  }, [devProf.load]);

  useEffect(() => {
    if (!signedIn || !profileEnabled) return;
    void loadFeedbackItems();
  }, [signedIn, profileEnabled, loadFeedbackItems]);

  useEffect(() => {
    if (!signedIn) {
      loadedLogin.current = null;
      setFeedbackItems([]);
      setLastRemoved(null);
      return;
    }
    if (!active || !me?.login || loadedLogin.current === me.login) return;
    loadedLogin.current = me.login;
    loadRecommendations();
    loadProfile();
  }, [active, signedIn, me?.login]);

  async function persistPreferences(
    payload: Pick<EditablePrefs, "interests" | "languages" | "topics"> & Partial<EditablePrefs>,
    successText: string,
  ): Promise<boolean> {
    setSaveMsg(null);
    try {
      const r = await fetch("/api/me/preferences", {
        method: "PUT",
        credentials: "same-origin",
        headers: { ...FETCH_HEADERS, "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (r.status === 401) {
        onExpired();
        throw new Error("Your session has expired. Please sign in again.");
      }
      if (!r.ok) throw new Error(await errorMessage(r));
      const saved = (await r.json()) as Preferences;
      syncPrefsState(saved);
      setSaveMsg({ ok: true, text: successText });
      loadRecommendations();
      void devProf.load("/api/me/profile", true);
      return true;
    } catch (err) {
      setSaveMsg({
        ok: false,
        text: err instanceof TypeError ? "Could not save. Please try again." : (err as Error).message,
      });
      return false;
    }
  }

  async function savePrefs(e: FormEvent) {
    e.preventDefault();
    const basePayload = {
      interests: prefs.interests.trim(),
      languages: list(prefs.languages),
      topics: list(prefs.topics),
    };
    await persistPreferences(
      profileEnabled
        ? {
            ...basePayload,
            added_interests: list(prefs.added_interests),
            learning_goals: list(prefs.learning_goals),
            declared_skills: list(prefs.declared_skills),
            dismissed_topics: list(prefs.dismissed_topics),
          }
        : basePayload,
      "Preferences saved.",
    );
  }

  async function saveCorrectionPatch(patch: Partial<EditablePrefs>, message: string): Promise<boolean> {
    return persistPreferences(
      {
        interests: prefs.interests.trim(),
        languages: list(prefs.languages),
        topics: list(prefs.topics),
        added_interests: patch.added_interests ?? list(prefs.added_interests),
        learning_goals: patch.learning_goals ?? list(prefs.learning_goals),
        declared_skills: patch.declared_skills ?? list(prefs.declared_skills),
        dismissed_topics: patch.dismissed_topics ?? list(prefs.dismissed_topics),
      },
      message,
    );
  }

  async function refreshProfile() {
    setProfileRefreshing(true);
    setNotice(null);
    try {
      const r = await fetch("/api/me/profile/refresh", {
        method: "POST",
        credentials: "same-origin",
        headers: FETCH_HEADERS,
      });
      if (r.status === 401) {
        onExpired();
        return;
      }
      if (!r.ok) throw new Error(await errorMessage(r));
      await devProf.load("/api/me/profile", true);
      setNotice("Developer profile refreshed.");
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Could not refresh profile.");
    } finally {
      setProfileRefreshing(false);
    }
  }

  async function handleUndoFeedback(repositoryId: number, fullName: string) {
    const err = await undoFeedbackRequest(repositoryId);
    if (err === "UNAUTH") {
      onExpired();
      return;
    }
    if (err) {
      setFeedbackNote(err);
      return;
    }
    setRemoved((prev) => {
      const next = new Set(prev);
      next.delete(repositoryId);
      return next;
    });
    setLastRemoved((prev) => (prev?.id === repositoryId ? null : prev));
    setFeedbackNote(`Undid feedback for ${fullName}.`);
    void loadFeedbackItems();
    loadRecommendations();
  }

  // Poll enrichment progress while the profile is being analysed; refresh once when it finishes.
  useEffect(() => {
    const data = rec.data;
    const login = data?.user;
    if (
      !signedIn ||
      rec.loading ||
      !login ||
      login !== me?.login ||
      data.status?.state !== "enriching" ||
      refreshed.current
    ) {
      setProgress(null);
      return;
    }
    setProgress({ done: data.status.done, total: data.status.total });
    const ctrl = new AbortController();
    const started = Date.now();
    let timer = 0;
    const tick = async () => {
      try {
        const r = await fetch("/api/recommendations/status", { signal: ctrl.signal });
        if (r.status === 401) {
          onExpired();
          return;
        }
        if (!r.ok) throw new Error(String(r.status));
        const s = (await r.json()) as EnrichStatus;
        setProgress({ done: s.done, total: s.total });
        if (s.state === "done") {
          refreshed.current = true;
          if (s.done === 0) {
            setNotice("We couldn't analyse your repositories. Try refreshing later.");
          } else if (await rec.load(recommendationUrl(language, false), true)) {
            setNotice(
              s.failed
                ? "Some repositories could not be analysed. Showing available matches."
                : "Updated with your latest matches.",
            );
          } else if (!ctrl.signal.aborted) {
            setNotice("Could not update your matches. Try refreshing later.");
          }
        } else if (s.state === "failed") {
          setNotice("We couldn't finish analysing your repositories. Try refreshing later.");
        } else if (s.state !== "none" && Date.now() - started < POLL_LIMIT_MS) {
          timer = window.setTimeout(tick, POLL_MS);
          return;
        } else {
          setNotice("Refresh later to check for more matches.");
        }
      } catch (e) {
        if ((e as Error).name === "AbortError") return;
        setNotice("Could not check progress. Try refreshing later.");
      }
      setProgress(null);
    };
    timer = window.setTimeout(tick, POLL_MS);
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
  }, [signedIn, me?.login, rec.data, rec.loading, rec.load, language, onExpired]);

  const r = rec.data?.user === me?.login ? rec.data : null;
  const p = r?.profile;
  const sections = r?.sections && r.sections.length > 0 ? r.sections : null;
  const visibleFlat = r?.results.filter((repo) => !removed.has(repo.id)) ?? [];
  const uniqueVisibleIds = new Set<number>();
  if (sections) {
    for (const s of sections) {
      for (const item of s.results) {
        if (!removed.has(item.id)) uniqueVisibleIds.add(item.id);
      }
    }
  }
  const count = sections ? uniqueVisibleIds.size : visibleFlat.length;

  function renderCard(x: Repo, position: number, sectionId?: string) {
    return (
      <RepoCard
        key={`${sectionId ?? "flat"}:${x.id}`}
        repo={x}
        onSimilar={onSimilar}
        recommendationPosition={position}
        attribution={{
          variant: r?.variant,
          feature_snapshot: r?.feature_snapshot,
          section: sectionId,
        }}
      >
        <RecommendationFeedback
          repo={x}
          position={position}
          mode={r?.mode ?? "profile"}
          strategy={r?.strategy ?? null}
          onExpired={onExpired}
          onSaved={(action) => {
            void loadFeedbackItems();
            setLastRemoved(null);
            if (action === "interested") setFeedbackNote(`Saved ${x.full_name} as Interested.`);
            else if (action === null) setFeedbackNote(`Cleared feedback for ${x.full_name}.`);
          }}
          onRemove={(activeCard) => {
            if (
              activeCard &&
              (document.activeElement === document.body || activeCard.contains(document.activeElement))
            ) {
              const neighbor = activeCard.nextElementSibling ?? activeCard.previousElementSibling;
              (neighbor?.querySelector<HTMLElement>(".stretched") ?? feedbackStatus.current)?.focus();
            }
            setRemoved((prev) => new Set(prev).add(x.id));
            setLastRemoved({ id: x.id, fullName: x.full_name });
            setFeedbackNote(`${x.full_name} removed from For You.`);
          }}
        />
      </RepoCard>
    );
  }

  return (
    <>
      <section className="hero">
        <h1>For You</h1>
        <p className="sub">Discover repositories matched to your GitHub activity and interests.</p>

        {!me ? (
          <p role="status">Checking sign-in…</p>
        ) : !signedIn ? (
          <section className="mine" aria-labelledby="mine-title">
            <h2 id="mine-title">Find projects that fit you</h2>
            <p>
              Sign in with GitHub to get suggestions based on your public starred and owned repositories, then save the
              topics and languages you want to explore.
            </p>
            {me?.signin_available === false ? (
              <p>GitHub sign-in is temporarily unavailable.</p>
            ) : (
              <a className="primary" href="/auth/github/login">
                Sign in with GitHub
              </a>
            )}
            {sessionExpired && <p className="notice small">Your session has expired. Please sign in again.</p>}
          </section>
        ) : (
          <section className="mine" aria-labelledby="mine-title">
            <h2 id="mine-title">Recommendations for @{me?.login}</h2>
            <button type="button" className="primary" disabled={rec.loading} onClick={() => loadRecommendations()}>
              Refresh recommendations
            </button>
            <details className="preferences">
              <summary>Edit interests</summary>
              <form className="interests" onSubmit={(e) => void savePrefs(e)}>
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
                <input
                  id="pref-languages"
                  value={prefs.languages}
                  onChange={(e) => setPrefs({ ...prefs, languages: e.target.value })}
                  placeholder="Python, TypeScript"
                />
                <label htmlFor="pref-topics">Your topics (comma-separated)</label>
                <input
                  id="pref-topics"
                  value={prefs.topics}
                  onChange={(e) => setPrefs({ ...prefs, topics: e.target.value })}
                  placeholder="databases, cli"
                />
                {profileEnabled && (
                  <>
                    <label htmlFor="pref-goals">Learning goals (comma-separated)</label>
                    <input
                      id="pref-goals"
                      value={prefs.learning_goals}
                      onChange={(e) => setPrefs({ ...prefs, learning_goals: e.target.value })}
                      placeholder="LangGraph, GraphRAG, MCP"
                    />
                    <label htmlFor="pref-dismissed">Dismissed topics (comma-separated)</label>
                    <input
                      id="pref-dismissed"
                      value={prefs.dismissed_topics}
                      onChange={(e) => setPrefs({ ...prefs, dismissed_topics: e.target.value })}
                      placeholder="career, brand-identity"
                    />
                  </>
                )}
                <div className="row">
                  <button type="submit" className="pill-btn">
                    Save
                  </button>
                  <span role="status" className={saveMsg && !saveMsg.ok ? "err-text" : "ok-text"}>
                    {saveMsg?.text}
                  </span>
                </div>
              </form>
            </details>
          </section>
        )}
        {signedIn && (
          <div className="controls">
            <LanguageSelect
              value={language}
              onChange={(value) => {
                setLanguage(value);
                loadRecommendations(value);
              }}
            />
          </div>
        )}
      </section>

      <main aria-busy={signedIn && rec.loading}>
        {signedIn && (
          <>
            {profileEnabled && (
              <DeveloperProfilePanel
                profile={devProf.data?.profile ?? null}
                loading={devProf.loading}
                error={devProf.error}
                refreshing={profileRefreshing}
                feedbackItems={feedbackItems}
                addedInterests={list(prefs.added_interests)}
                onRefreshProfile={() => void refreshProfile()}
                onSaveCorrections={saveCorrectionPatch}
                onUndoFeedback={handleUndoFeedback}
                onRetry={loadProfile}
              />
            )}

            <div className="summary" aria-live="polite">
              {rec.loading
                ? "Loading recommendations…"
                : r &&
                  `${count} ${count === 1 ? "recommendation" : "recommendations"} for @${r.user}` +
                    (p && (r.mode === "profile" || r.mode === "blended")
                      ? ` · based on ${p.starred} starred and ${p.owned} owned repositories (${p.catalog_matched} matched)`
                      : "") +
                    (r.activity_fetched_at ? ` · Activity synced ${timeAgo(r.activity_fetched_at)}` : "") +
                    (r.eligibility_policy === "stars30" ? " · Active 30+ star filter" : "")}
            </div>
            {progress && (
              <div className="notice small progress" role="status">
                <span className="spinner" aria-hidden="true" />
                Analysing your repositories: {progress.done}/{progress.total}
                <progress value={progress.done} max={Math.max(progress.total, 1)} aria-hidden="true" />
              </div>
            )}
            {rec.error && <ErrorNotice message={rec.error} onRetry={rec.retry} />}
            {rec.loading && !r ? (
              <Skeleton />
            ) : (
              r && (
                <>
                  {notice && <div className="notice small info">{notice}</div>}
                  {MODE_NOTES[r.mode] && <div className="notice small">{MODE_NOTES[r.mode]}</div>}
                  {p && !p.complete && (
                    <div className="notice small">
                      Partial profile: only part of your repositories could be analysed, so results may be less precise.
                    </div>
                  )}
                  {p?.notes.map((n) => (
                    <div key={n} className="notice small">
                      {n}
                    </div>
                  ))}
                  <div role="status" ref={feedbackStatus} tabIndex={-1} className="ok-text feedback-status">
                    {feedbackNote && <span>{feedbackNote}</span>}
                    {lastRemoved && (
                      <button
                        type="button"
                        className="pill-btn"
                        disabled={undoPending}
                        onClick={() => {
                          setUndoPending(true);
                          void handleUndoFeedback(lastRemoved.id, lastRemoved.fullName).finally(() =>
                            setUndoPending(false),
                          );
                        }}
                      >
                        {undoPending ? "Undoing…" : "Undo"}
                      </button>
                    )}
                  </div>
                  {count === 0 && (
                    <div className="notice">
                      No recommendations found. Try describing your interests or adding languages and topics.
                    </div>
                  )}
                  {sections ? (
                    <>
                      <nav className="section-nav" aria-label="Recommendation sections">
                        {sections.map((sec) => (
                          <a key={sec.id} href={`#rec-sec-${sec.id}`} className="pill-btn">
                            {sec.title}
                          </a>
                        ))}
                      </nav>
                      {sections.map((sec) => {
                        const items = sec.results.filter((item) => !removed.has(item.id));
                        return (
                          <section
                            key={sec.id}
                            id={`rec-sec-${sec.id}`}
                            className="rec-section"
                            aria-labelledby={`rec-head-${sec.id}`}
                          >
                            <div className="rec-section-head">
                              <h2 id={`rec-head-${sec.id}`}>{sec.title}</h2>
                              <p className="summary">{sec.subtitle}</p>
                            </div>
                            {items.length === 0 ? (
                              <div className="notice small">
                                {sec.fallback_note ?? "No matches found in this section."}
                              </div>
                            ) : (
                              <div className="grid">
                                {sec.results.map((x, i) =>
                                  removed.has(x.id) ? null : renderCard(x, i + 1, sec.id),
                                )}
                              </div>
                            )}
                          </section>
                        );
                      })}
                    </>
                  ) : (
                    <div className="grid">
                      {r.results.map((x, i) => (removed.has(x.id) ? null : renderCard(x, i + 1)))}
                    </div>
                  )}
                </>
              )
            )}
          </>
        )}
      </main>
    </>
  );
}

export function Explore({ similarRequest, active }: { similarRequest: SimilarRequest | null; active: boolean }) {
  const [language, setLanguage] = useState("");
  const submitted = useRef("");
  const [repo, setRepo] = useState("");
  const sim = useApi<SimilarResult>();
  const popular = useApi<{ results: Repo[] }>();
  const similarRef = useRef<HTMLElement>(null);
  function selectSimilar(name: string) {
    setRepo(name);
    runSimilar(name);
  }

  function runSimilar(value: string, lang = language) {
    const v = value.trim();
    if (!v) return;
    track("similar");
    submitted.current = v;
    const params = new URLSearchParams({ repo: v, limit: "12" });
    if (lang) params.set("language", lang);
    void sim.load(`/api/similar?${params}`);
    similarRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  useEffect(() => {
    if (similarRequest) selectSimilar(similarRequest.repo);
  }, [similarRequest]);

  const popularKey = useRef<string | null>(null);
  useEffect(() => {
    if (!active || popularKey.current === language) return;
    popularKey.current = language;
    const params = new URLSearchParams({ limit: "12" });
    if (language) params.set("language", language);
    void popular.load(`/api/popular?${params}`);
  }, [active, language, popular.load]);

  return (
    <main>
      <section className="hero">
        <h1>Explore</h1>
        <p className="sub">Find projects like a repository you know or browse popular projects.</p>
        <div className="controls">
          <LanguageSelect
            value={language}
            onChange={(value) => {
              setLanguage(value);
              if (submitted.current) runSimilar(submitted.current, value);
            }}
          />
        </div>
      </section>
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
                {sim.data.results.length} results
              </div>
              {sim.data.note && <div className="notice small">{sim.data.note}</div>}
              {sim.data.results.length === 0 && (
                <div className="notice">No similar repositories found. Try a different repository or language.</div>
              )}
              <div className="grid">
                {sim.data.results.map((x) => (
                  <RepoCard key={x.id} repo={x} onSimilar={selectSimilar} />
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
        <p className="summary">
          The most-starred repositories{language ? ` in ${language}` : ""}, the same for everyone.
        </p>
        {popular.error && <ErrorNotice message={popular.error} onRetry={popular.retry} />}
        {popular.loading ? (
          <Skeleton count={3} />
        ) : (
          <div className="grid">
            {popular.data?.results.length === 0 && (
              <div className="notice">No popular projects found. Try another language.</div>
            )}
            {popular.data?.results.map((x) => (
              <RepoCard key={x.id} repo={x} onSimilar={selectSimilar} />
            ))}
          </div>
        )}
      </details>
    </main>
  );
}
