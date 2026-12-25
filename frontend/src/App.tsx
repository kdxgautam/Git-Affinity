import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { flushSync } from "react-dom";
import { discardEvents, track } from "./analytics";
import { BookmarkNotice, BookmarksProvider, SavedPanel, SavedTabCount } from "./bookmarks";
import { DeleteAccount, Feedback } from "./Feedback";
import { HomePreview } from "./HomePreview";
import Recommend, { type Me } from "./Recommend";
import { ErrorNotice, FETCH_HEADERS, LanguageSelect, RepoCard, Skeleton, useApi, type Repo } from "./shared";
import { useRecommendations } from "./useRecommendations";

type SearchResult = {
  query: string;
  mode: string;
  next_cursor?: string | null;
  exact_match: Repo | null;
  results: Repo[];
};

type Stats = {
  repositories: number;
  organizations: number;
};

const EXAMPLES = ["Voice AI agents", "Rust databases", "Accessible React UI"];
const NO_FILTERS = { language: "", stars_min: "", license_id: "", days: "" };

const TABS = [
  { id: "home", label: "Home" },
  { id: "recommend", label: "For You" },
  { id: "saved", label: "Saved" },
] as const;
type Tab = (typeof TABS)[number]["id"];
export type HomeMode = "preview" | "search" | "similar";

function hashRoute(rawHash: string): { tab: Tab; mode: HomeMode } {
  const path = rawHash.split("?")[0];
  if (path === "#recommend") return { tab: "recommend", mode: "preview" };
  if (path === "#saved") return { tab: "saved", mode: "preview" };
  if (path === "#similar") return { tab: "home", mode: "similar" };
  if (path === "#search" && rawHash.includes("?")) {
    const q = new URLSearchParams(rawHash.slice("#search?".length)).get("q") ?? "";
    if (q.trim().length >= 2) return { tab: "home", mode: "search" };
  }
  return { tab: "home", mode: "preview" };
}

const signinFailed = new URLSearchParams(window.location.search).get("signin") === "failed";

export default function App() {
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState(NO_FILTERS);
  const [expanded, setExpanded] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const activeFilters = Object.values(filters).filter(Boolean).length;

  useEffect(() => {
    function shortcut(e: globalThis.KeyboardEvent) {
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
      if (e.target instanceof Element && e.target.closest("input, textarea, select, [contenteditable], dialog")) return;
      if (!input.current?.getClientRects().length) return;
      e.preventDefault();
      input.current.focus();
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);

  const searchHash = useRef("#home");
  const submitted = useRef("");
  const submittedHashParams = useRef("");
  const paging = useRef(false);
  const [meFailed, setMeFailed] = useState(false);
  const [sessionNotice, setSessionNotice] = useState("");
  const sessionChannel = useRef<BroadcastChannel | null>(null);
  const sessionMessage = useRef<HTMLParagraphElement>(null);
  const sessionCheck = useRef<AbortController | null>(null);
  const [expired, setExpired] = useState(false);
  const [stats, setStats] = useState<Stats | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [theme, setTheme] = useState<"light" | "dark">(() =>
    document.documentElement.dataset.theme === "dark" ? "dark" : "light",
  );
  const initialRoute = hashRoute(location.hash);

  function toggleTheme(e: MouseEvent<HTMLButtonElement>) {
    const next = theme === "dark" ? "light" : "dark";
    const applyTheme = () => {
      setTheme(next);
      if (next === "dark") document.documentElement.dataset.theme = "dark";
      else delete document.documentElement.dataset.theme;
      const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
      if (meta) meta.content = next === "dark" ? "#0b0d12" : "#ffffff";
      try {
        localStorage.setItem("ga-theme", next);
      } catch {
        /* ignore storage errors */
      }
    };

    const doc = document as Document & {
      startViewTransition?: (cb: () => void) => { ready: Promise<void> };
    };
    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    if (!doc.startViewTransition || reduceMotion) {
      applyTheme();
      return;
    }

    const rect = e.currentTarget.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    const endRadius = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y));

    const transition = doc.startViewTransition(() => {
      flushSync(applyTheme);
    });
    void transition.ready
      .then(() => {
        document.documentElement.animate(
          {
            clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${endRadius}px at ${x}px ${y}px)`],
          },
          {
            duration: 750,
            easing: "cubic-bezier(0.22, 1, 0.36, 1)",
            pseudoElement: "::view-transition-new(root)",
          },
        );
      })
      .catch(() => {
        /* transition aborted or unsupported */
      });
  }
  const [tab, setTab] = useState<Tab>(initialRoute.tab);
  const [homeMode, setHomeMode] = useState<HomeMode>(initialRoute.mode);
  const [similarRepo, setSimilarRepo] = useState("");
  const [scrollToPopular, setScrollToPopular] = useState(false);
  const [targetSectionId, setTargetSectionId] = useState<string | null>(null);
  const search = useApi<SearchResult>();
  const searchActiveRef = useRef(false);
  searchActiveRef.current = Boolean(search.data || search.loading);
  const tabRefs = useRef<Record<Tab, HTMLButtonElement | null>>({ home: null, recommend: null, saved: null });

  const expireRef = useRef<() => void>(() => {});
  const sharedRecs = useRecommendations(useCallback(() => expireRef.current(), []));
  const clearSharedRecs = sharedRecs.clearRecommendations;

  const clearSession = useCallback(() => {
    sessionCheck.current?.abort();
    discardEvents();
    clearSharedRecs();
    setMeFailed(false);
    setMe({ authenticated: false, login: null, avatar_url: null, preferences: null });
  }, [clearSharedRecs]);

  const expire = useCallback(() => {
    clearSession();
    setExpired(true);
  }, [clearSession]);

  expireRef.current = expire;

  function signedOut(deleted = false) {
    clearSession();
    sessionChannel.current?.postMessage("signed-out");
    setSessionNotice(deleted ? "Your GitAffinity data has been deleted." : "Signed out.");
  }

  useEffect(() => {
    if (sessionNotice) sessionMessage.current?.focus();
  }, [sessionNotice]);

  useEffect(() => {
    const suffix =
      tab === "recommend"
        ? "For You"
        : tab === "saved"
          ? "Saved"
          : "Find open source worth contributing to";
    document.title = "GitAffinity — " + suffix;
    const robots = document.querySelector<HTMLMetaElement>('meta[name="robots"]');
    if (robots) robots.content = tab === "home" ? "index,follow" : "noindex,nofollow";
  }, [tab]);

  const runSearch = useCallback(
    (q: string, values: typeof NO_FILTERS, push = true) => {
      const text = q.trim();
      if (text.length < 2) return;
      const params = new URLSearchParams({ q: text });
      for (const [key, value] of Object.entries(values)) if (value) params.set(key, value);
      setTab("home");
      setHomeMode("search");
      if (push) {
        const nextHash = "#search?" + params;
        searchHash.current = nextHash;
        if (location.hash !== nextHash) history.pushState(null, "", nextHash);
      }
      submittedHashParams.current = params.toString();
      params.delete("days");
      if (["30", "90", "365"].includes(values.days)) {
        params.set("pushed_from", new Date(Date.now() - Number(values.days) * 86400000).toISOString());
      }
      params.set("limit", "18");
      submitted.current = params.toString();
      paging.current = false;
      void search.load("/api/search?" + params);
    },
    [search.load],
  );

  useEffect(() => {
    function onHash() {
      const raw = location.hash || "#home";
      const path = raw.split("?")[0];
      if (path === "#recommend") {
        setTab("recommend");
        return;
      }
      if (path === "#saved") {
        setTab("saved");
        return;
      }
      setTab("home");
      if (path === "#similar") {
        const params = new URLSearchParams(raw.includes("?") ? raw.slice("#similar?".length) : "");
        setSimilarRepo((params.get("repo") ?? "").slice(0, 200));
        setFilters(NO_FILTERS);
        setHomeMode("similar");
        searchHash.current = raw;
        return;
      }
      if (path === "#search" && raw.includes("?")) {
        const params = new URLSearchParams(raw.slice("#search?".length));
        const q = (params.get("q") ?? "").slice(0, 200);
        const restored = {
          language: params.get("language") ?? "",
          stars_min: params.get("stars_min") ?? "",
          license_id: params.get("license_id") ?? "",
          days: params.get("days") ?? "",
        };
        const canonical = new URLSearchParams({ q: q.trim() });
        for (const [key, value] of Object.entries(restored)) if (value) canonical.set(key, value);
        setFilters(restored);
        setQuery(q);
        searchHash.current = raw;
        if (q.trim().length >= 2) {
          setHomeMode("search");
          if (canonical.toString() === submittedHashParams.current && searchActiveRef.current) {
            return;
          }
          runSearch(q, restored, false);
        } else {
          setHomeMode("preview");
          setFilters(NO_FILTERS);
          submitted.current = "";
          submittedHashParams.current = "";
          search.clear();
        }
        return;
      }
      setHomeMode("preview");
      setQuery("");
      setFilters(NO_FILTERS);
      submitted.current = "";
      submittedHashParams.current = "";
      search.clear();
      searchHash.current = raw;
      if (path === "#explore") {
        setScrollToPopular(true);
      } else if (path === "#search") {
        window.setTimeout(() => input.current?.focus(), 0);
      }
    }
    onHash();
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [runSearch, search.clear]);

  const loadMe = useCallback(() => {
    setMeFailed(false);
    sessionCheck.current?.abort();
    const ctrl = new AbortController();
    sessionCheck.current = ctrl;
    fetch("/api/me", { credentials: "same-origin", signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((user) => {
        if (ctrl.signal.aborted) return;
        if (user) setMe(user);
        else setMeFailed(true);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) setMeFailed(true);
      });
  }, []);

  useEffect(() => {
    function restored(e: PageTransitionEvent) {
      if (e.persisted) {
        setMe(null);
        loadMe();
      }
    }
    window.addEventListener("pageshow", restored);
    const channel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("ga-session") : null;
    sessionChannel.current = channel;
    if (channel)
      channel.onmessage = () => {
        clearSession();
        setSessionNotice("Signed out in another tab.");
      };
    return () => {
      window.removeEventListener("pageshow", restored);
      channel?.close();
    };
  }, [clearSession, loadMe]);

  useEffect(() => {
    loadMe();
    fetch("/api/stats")
      .then((r) => (r.ok ? r.json() : null))
      .then(setStats)
      .catch(() => setStats(null));
  }, [loadMe]);

  const signedIn = !!me?.authenticated && !expired;

  useEffect(() => {
    if (!signedIn || tab !== "home" || homeMode !== "preview" || !me?.login) return;
    sharedRecs.ensureLoaded(me.login);
  }, [signedIn, tab, homeMode, me?.login, sharedRecs.ensureLoaded]);

  function switchTab(t: Tab) {
    setTab(t);
    const hash =
      t === "home"
        ? searchHash.current.startsWith("#recommend") || searchHash.current.startsWith("#saved")
          ? "#home"
          : searchHash.current
        : t === "recommend"
          ? "#recommend"
          : "#saved";
    if (location.hash !== hash) history.pushState(null, "", hash);
  }

  function openForYou(sectionId?: string) {
    setTargetSectionId(sectionId ?? null);
    setTab("recommend");
    if (location.hash !== "#recommend") history.pushState(null, "", "#recommend");
  }

  function backToHome() {
    setTab("home");
    setHomeMode("preview");
    setSimilarRepo("");
    setQuery("");
    setFilters(NO_FILTERS);
    submitted.current = "";
    submittedHashParams.current = "";
    search.clear();
    searchHash.current = "#home";
    if (location.hash !== "#home") history.pushState(null, "", "#home");
  }

  function onTabKey(e: KeyboardEvent) {
    const visible = TABS.filter((t) => t.id !== "saved" || signedIn);
    const i = visible.findIndex((t) => t.id === tab);
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: visible.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const t = visible[(next + visible.length) % visible.length].id;
    switchTab(t);
    tabRefs.current[t]?.focus();
  }

  function showSimilar(repo: string) {
    const clean = repo.trim();
    const params = clean ? "?" + new URLSearchParams({ repo: clean }) : "";
    const nextHash = "#similar" + params;
    setTab("home");
    setHomeMode("similar");
    setSimilarRepo(clean);
    searchHash.current = nextHash;
    if (location.hash !== nextHash) history.pushState(null, "", nextHash);
  }

  async function signOut() {
    const response = await fetch("/auth/logout", {
      method: "POST",
      headers: FETCH_HEADERS,
      credentials: "same-origin",
    }).catch(() => null);
    if (response?.ok) signedOut();
    else setSessionNotice("Sign-out could not be confirmed. Check your connection and try again.");
  }

  function run(q: string, values = filters, push = true) {
    runSearch(q, values, push);
  }

  function applyFilters(next: typeof filters) {
    setFilters(next);
    const previous = new URLSearchParams(submitted.current).get("q");
    if (previous) run(previous, next);
  }

  function filter(key: keyof typeof filters, value: string) {
    applyFilters({ ...filters, [key]: value });
  }

  function clearSearch() {
    setQuery("");
    submitted.current = "";
    submittedHashParams.current = "";
    search.clear();
    setHomeMode("preview");
    searchHash.current = "#home";
    if (location.hash.startsWith("#search?")) history.pushState(null, "", "#home");
    input.current?.focus();
  }

  function loadMore() {
    if (!result?.next_cursor) return;
    const params = new URLSearchParams(submitted.current);
    params.set("cursor", result.next_cursor);
    if (result.mode === "lexical") params.set("mode", "keyword");
    paging.current = true;
    void search.load("/api/search?" + params, false, (page) => {
      const unique = new Map([...result.results, ...page.results].map((repo) => [repo.id, repo]));
      return { ...page, exact_match: result.exact_match, results: [...unique.values()] };
    });
  }

  const result = search.data;
  const empty = result && result.results.length === 0 && !result.exact_match;
  const results = result?.results.filter((r) => r.id !== result.exact_match?.id) ?? [];

  useEffect(() => {
    if (!result || paging.current) return;
    track("search");
    if (empty) track("zero_results");
  }, [result, empty]);

  const inPreview = homeMode === "preview";
  const count = results.length + (result?.exact_match ? 1 : 0);

  return (
    <BookmarksProvider signedIn={signedIn} onExpired={expire}>
      <div className="page app-page">
        <header className="topbar">
          <button type="button" className="logo logo-btn" onClick={backToHome} aria-label="GitAffinity home">
            <img src="/brand/gitaffinity-mark.svg" alt="GitAffinity" width={28} height={28} />
            <span className="brand-name" aria-hidden="true">
              GitAffinity
            </span>
          </button>
          <div className="tabs" role="tablist" aria-label="Sections" onKeyDown={onTabKey}>
            {TABS.filter((t) => t.id !== "saved" || signedIn).map((t) => (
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
                {t.id === "saved" && <SavedTabCount />}
              </button>
            ))}
          </div>
        <div className="account">
          <button
            type="button"
            className="theme-toggle"
            onClick={(e) => toggleTheme(e)}
            aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
            title={theme === "dark" ? "Light mode" : "Dark mode"}
          >
            {theme === "dark" ? (
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="4" />
                <path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32 1.41-1.41" />
              </svg>
            ) : (
              <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
              </svg>
            )}
          </button>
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
              <svg width="18" height="18" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
                <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82A7.65 7.65 0 0 1 8 3.86c.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8 8 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
              </svg>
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

      {sessionNotice && (
        <p className="notice small" role="status" ref={sessionMessage} tabIndex={-1}>
          {sessionNotice}
        </p>
      )}
      <BookmarkNotice />
      <div id="panel-recommend" role="tabpanel" aria-labelledby="tab-recommend" hidden={tab !== "recommend"}>
        {meFailed ? (
          <ErrorNotice message="Could not check your sign-in. Please try again." onRetry={loadMe} />
        ) : (
          <Recommend
            key={me?.login}
            onSimilar={showSimilar}
            onExpired={expire}
            sessionExpired={expired}
            me={me}
            active={tab === "recommend"}
            shared={sharedRecs}
            targetSectionId={targetSectionId}
            onTargetSectionHandled={() => setTargetSectionId(null)}
          />
        )}
      </div>

      <div id="panel-home" role="tabpanel" aria-labelledby="tab-home" hidden={tab !== "home"}>
        <section className={inPreview ? "hero home-top-hero" : "hero compact"}>
          <h1 className={inPreview ? "" : "sr-only"}>
            Find open source <span>worth contributing to</span>
          </h1>
          {inPreview && (
            <p className="sub">
              Explore curated repositories matched to your GitHub stack, or search by what you want to build next.
            </p>
          )}
          <form
            className="search"
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              run(query);
            }}
          >
            <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <circle cx="10" cy="10" r="7" /><path d="m15.5 15.5 6 6" />
            </svg>
            <input
              ref={input}
              onKeyDown={(e) => {
                if (e.key === "Escape" && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  clearSearch();
                }
              }}
              type="search"
              value={query}
              maxLength={200}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="What open-source project are you looking for?"
              aria-label="Search repositories"
            />
            {query || homeMode === "search" ? (
              <button type="button" className="clear-query" aria-label="Clear search" onClick={clearSearch}>×</button>
            ) : <kbd aria-hidden="true">/</kbd>}
            <button type="submit" disabled={search.loading || query.trim().length < 2}>
              {search.loading ? "Searching…" : "Search"}
            </button>
          </form>
          {inPreview && (
            <div className="examples">
              <span>Popular:</span>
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
          {inPreview && me && (
            <div className="home-spotlight-ribbon">
              {signedIn ? (
                <>
                  <div className="spotlight-text">
                    <span className="spotlight-badge">For You</span>
                    <span>
                      Personalized matches ready for <strong>@{me.login}</strong>
                    </span>
                  </div>
                  <button type="button" className="spotlight-cta" onClick={() => openForYou()}>
                    Open full For You →
                  </button>
                </>
              ) : (
                <>
                  <div className="spotlight-text">
                    <span className="spotlight-badge">Personalized</span>
                    <span>
                      Match {stats ? stats.repositories.toLocaleString() : "curated"} repos to your GitHub stars, code
                      &amp; learning goals.
                    </span>
                  </div>
                  {me.signin_available !== false && (
                    <a className="spotlight-cta" href="/auth/github/login">
                      Sign in with GitHub
                    </a>
                  )}
                </>
              )}
            </div>
          )}
          {inPreview && expired && !signedIn && (
            <p className="notice small home-expiry">Your session has expired. Please sign in again.</p>
          )}
          {homeMode === "search" && (
            <>
              <div className="controls">
                <LanguageSelect value={filters.language} onChange={(v) => filter("language", v)} />
                <button
                  className="filters-toggle"
                  type="button"
                  aria-expanded={expanded}
                  aria-controls="more-filters"
                  onClick={() => setExpanded(!expanded)}
                >
                  <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                    <path d="M1 6h4m4 0h10M1 14h10m4 0h4"/><circle cx="7" cy="6" r="2"/><circle cx="13" cy="14" r="2"/>
                  </svg>
                  Filters{activeFilters > 0 && ` (${activeFilters})`}
                </button>
                {activeFilters > 0 && (
                  <button type="button" className="reset" onClick={() => applyFilters(NO_FILTERS)}>
                    Clear all
                  </button>
                )}
              </div>
              <div className="controls" id="more-filters" hidden={!expanded}>
                <select
                  aria-label="Minimum stars"
                  value={filters.stars_min}
                  onChange={(e) => filter("stars_min", e.target.value)}
                >
                  <option value="">Any stars</option>
                  {[10, 100, 1000, 10000].map((n) => (
                    <option key={n} value={n}>
                      {n.toLocaleString()}+ stars
                    </option>
                  ))}
                </select>
                <select
                  aria-label="License"
                  value={filters.license_id}
                  onChange={(e) => filter("license_id", e.target.value)}
                >
                  <option value="">Any license</option>
                  {["MIT", "Apache-2.0", "BSD-3-Clause", "GPL-3.0", "MPL-2.0"].map((id) => (
                    <option key={id}>{id}</option>
                  ))}
                </select>
                <select aria-label="Recent activity" value={filters.days} onChange={(e) => filter("days", e.target.value)}>
                  <option value="">Any activity</option>
                  {[30, 90, 365].map((n) => (
                    <option key={n} value={n}>
                      Active in {n} days
                    </option>
                  ))}
                </select>
              </div>
            </>
          )}
        </section>

        {homeMode === "search" ? (
          <main aria-busy={search.loading}>
            <div className="home-back-bar">
              <button type="button" className="pill-btn" onClick={backToHome}>
                ← Back to Home
              </button>
              <div className="summary" aria-live="polite">
                {search.loading ? "Searching…" : result && `${count} ${count === 1 ? "result" : "results"}`}
              </div>
            </div>
            {result && !search.loading && result.query !== query.trim() && (
              <p className="small">Showing results for “{result.query}”</p>
            )}
            {search.error && <ErrorNotice message={search.error} onRetry={search.retry} />}
            {search.loading && !paging.current ? (
              <Skeleton />
            ) : (
              <>
                {result?.mode === "lexical" && (
                  <p className="notice small">
                    Showing matches based on the words in your search. Try shorter phrases for more results.
                  </p>
                )}
                {result?.exact_match && (
                  <RepoCard repo={result.exact_match} badge="Exact name match" onSimilar={showSimilar} />
                )}
                {empty && (
                  <div className="notice">
                    No matching repositories for “{result.query}”.{" "}
                    {activeFilters ? (
                      <button type="button" className="reset" onClick={() => applyFilters(NO_FILTERS)}>
                        Search without filters
                      </button>
                    ) : (
                      "Try a broader term or paste a repository URL."
                    )}
                  </div>
                )}
                <div className="grid">
                  {results.map((r) => (
                    <RepoCard key={r.id} repo={r} onSimilar={showSimilar} />
                  ))}
                </div>
                {result?.next_cursor && !search.error && (
                  <div className="controls">
                    <button type="button" className="pill-btn" disabled={search.loading} onClick={loadMore}>
                      Load more
                    </button>
                  </div>
                )}
              </>
            )}
          </main>
        ) : (
          <HomePreview
            shared={sharedRecs}
            me={me}
            signedIn={signedIn}
            active={tab === "home"}
            homeMode={homeMode}
            similarRepo={similarRepo}
            scrollToPopular={scrollToPopular}
            onScrollToPopularHandled={() => setScrollToPopular(false)}
            onOpenForYou={openForYou}
            onSimilar={showSimilar}
            onBackHome={backToHome}
          />
        )}
      </div>

      <div id="panel-saved" role="tabpanel" aria-labelledby="tab-saved" hidden={tab !== "saved"}>
        <SavedPanel
          signedIn={signedIn}
          signinAvailable={me?.signin_available !== false}
          onSimilar={showSimilar}
          onBrowseHome={backToHome}
        />
      </div>

      <footer>
        <Feedback signedIn={me?.authenticated === true} />
        <a href="/privacy.html">Privacy Policy</a>
        <a href="/terms.html">Terms of Use</a>
        {me?.authenticated && me.login && (
          <DeleteAccount login={me.login} onExpired={expire} onDeleted={() => signedOut(true)} />
        )}
        <span className="footer-credit">
          Built by{" "}
          <a href="https://kdxgautam.tech" target="_blank" rel="noopener noreferrer">
            kdxgautam.tech
          </a>
        </span>
      </footer>
      </div>
    </BookmarksProvider>
  );
}
