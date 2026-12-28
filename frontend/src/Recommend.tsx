import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import DeveloperProfilePanel, {
  undoFeedbackRequest,
  type DeveloperProfile,
  type EditablePrefs,
  type SavedFeedbackItem,
} from "./DeveloperProfilePanel";
import { recommendationUrl, type SharedRecommendations } from "./useRecommendations";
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

export type RecommendResult = {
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

/** Cards shown per section before "Show all". */
const SECTION_PREVIEW = 3;

/** Plain-language section descriptions (server copy is the fallback). */
const SECTION_COPY: Record<string, string> = {
  recommended: "Matched to your GitHub activity and saved interests.",
  interests: "Based on the interests and topics you chose.",
  contributing: "Active projects whose contributing guide welcomes outside contributors.",
  emerging: "Smaller, active projects (30–99 ★) that fit your profile.",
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
        aria-label="Interested"
        aria-pressed={interested}
        title={interested ? "Saved as interested — click to undo" : "Interested — show more like this"}
        className={interested ? "icon-btn saved" : "icon-btn"}
        onClick={() => void (interested ? undoInterested() : send("interested"))}
      >
        <svg viewBox="0 0 24 24" width="17" height="17" fill={interested ? "currentColor" : "none"} stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M7 10v12M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
        </svg>
      </button>
      <button
        type="button"
        className="icon-btn"
        disabled={pending}
        aria-label="Not interested"
        title="Not interested — show fewer like this"
        onClick={() => void send("not_interested")}
      >
        <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M17 14V2M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" />
        </svg>
      </button>
      <button
        type="button"
        className="icon-btn"
        disabled={pending}
        aria-label="Hide repository"
        title="Hide — never show this repository again"
        onClick={() => void send("hide")}
      >
        <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <path d="M18 6 6 18M6 6l12 12" />
        </svg>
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
  shared,
  targetSectionId,
  onTargetSectionHandled,
}: {
  onSimilar: (repo: string) => void;
  sessionExpired: boolean;
  onExpired: () => void;
  me: Me | null;
  active: boolean;
  shared: SharedRecommendations;
  targetSectionId: string | null;
  onTargetSectionHandled: () => void;
}) {
  const {
    rec,
    language,
    setLanguage,
    removed,
    markRemoved,
    restoreRemoved,
    loadRecommendations,
    ensureLoaded,
    notice,
    setNotice,
    progress,
    setProgress,
    refreshed,
  } = shared;
  const feedbackStatus = useRef<HTMLDivElement>(null);
  const [feedbackNote, setFeedbackNote] = useState("");
  const [lastRemoved, setLastRemoved] = useState<{ id: number; fullName: string } | null>(null);
  const [undoPending, setUndoPending] = useState(false);
  const [expandedSections, setExpandedSections] = useState<Set<string>>(() => new Set());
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
  const [profileRefreshing, setProfileRefreshing] = useState(false);
  const [feedbackItems, setFeedbackItems] = useState<SavedFeedbackItem[]>([]);
  const loadedProfileLogin = useRef<string | null>(null);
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

  const loadProfile = useCallback(() => {
    void devProf.load("/api/me/profile", true);
  }, [devProf.load]);

  useEffect(() => {
    if (!signedIn || !profileEnabled) return;
    void loadFeedbackItems();
  }, [signedIn, profileEnabled, loadFeedbackItems]);

  useEffect(() => {
    if (!signedIn) {
      loadedProfileLogin.current = null;
      setFeedbackItems([]);
      setLastRemoved(null);
      return;
    }
    if (!active || !me?.login) return;
    ensureLoaded(me.login);
    if (loadedProfileLogin.current !== me.login) {
      loadedProfileLogin.current = me.login;
      loadProfile();
    }
  }, [active, signedIn, me?.login, ensureLoaded, loadProfile]);

  useEffect(() => {
    if (!active || !targetSectionId || !rec.data?.sections?.length) return;
    const el = document.getElementById(`rec-sec-${targetSectionId}`);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    onTargetSectionHandled();
  }, [active, targetSectionId, rec.data?.sections, onTargetSectionHandled]);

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
    restoreRemoved(repositoryId);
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
            markRemoved(x.id);
            setLastRemoved({ id: x.id, fullName: x.full_name });
            setFeedbackNote(`${x.full_name} removed from For You.`);
          }}
        />
      </RepoCard>
    );
  }

  return (
    <>
      <section className={signedIn ? "hero foryou-hero" : "hero"}>
        {!signedIn && (
          <>
            <h1>For You</h1>
            <p className="sub">Discover repositories matched to your GitHub activity and interests.</p>
          </>
        )}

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
          <header className="foryou-header" aria-labelledby="mine-title">
            <div className="foryou-header-top">
              <div className="foryou-title-group">
                <h1>For You</h1>
                <h2 id="mine-title" className="foryou-subtitle">
                  Recommendations for @{me?.login}
                </h2>
              </div>
              <div className="foryou-bar-actions">
                <LanguageSelect
                  value={language}
                  onChange={(value) => {
                    setLanguage(value);
                    loadRecommendations(value);
                  }}
                />
                <button
                  type="button"
                  className="pill-btn"
                  aria-label="Refresh recommendations"
                  title="Refresh recommendations"
                  disabled={rec.loading}
                  onClick={() => loadRecommendations()}
                >
                  <span aria-hidden="true">↻</span> Refresh
                </button>
              </div>
            </div>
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
          </header>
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
                      ? ` · from ${p.starred} starred and ${p.owned} owned repos`
                      : "") +
                    (r.activity_fetched_at ? ` · synced ${timeAgo(r.activity_fetched_at)}` : "")}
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
                          <button
                            key={sec.id}
                            type="button"
                            className="pill-btn"
                            onClick={() =>
                              document
                                .getElementById(`rec-sec-${sec.id}`)
                                ?.scrollIntoView({ behavior: "smooth", block: "start" })
                            }
                          >
                            {sec.title}
                          </button>
                        ))}
                      </nav>
                      {sections.map((sec) => {
                        const visible = sec.results
                          .map((x, i) => ({ x, position: i + 1 }))
                          .filter(({ x }) => !removed.has(x.id));
                        const isExpanded = expandedSections.has(sec.id);
                        const shown = isExpanded ? visible : visible.slice(0, SECTION_PREVIEW);
                        return (
                          <section
                            key={sec.id}
                            id={`rec-sec-${sec.id}`}
                            className="rec-section"
                            aria-labelledby={`rec-head-${sec.id}`}
                          >
                            <div className="rec-section-head">
                              <h2 id={`rec-head-${sec.id}`}>{sec.title}</h2>
                              <p className="summary">{SECTION_COPY[sec.id] ?? sec.subtitle}</p>
                            </div>
                            {visible.length === 0 ? (
                              <div className="notice small">
                                {sec.fallback_note ?? "No matches found in this section."}
                              </div>
                            ) : (
                              <>
                                <div className="grid">
                                  {shown.map(({ x, position }) => renderCard(x, position, sec.id))}
                                </div>
                                {visible.length > SECTION_PREVIEW && (
                                  <button
                                    type="button"
                                    className="pill-btn section-more"
                                    aria-expanded={isExpanded}
                                    onClick={() =>
                                      setExpandedSections((prev) => {
                                        const next = new Set(prev);
                                        if (next.has(sec.id)) next.delete(sec.id);
                                        else next.add(sec.id);
                                        return next;
                                      })
                                    }
                                  >
                                    {isExpanded ? "Show fewer" : `Show all ${visible.length}`}
                                  </button>
                                )}
                              </>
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
