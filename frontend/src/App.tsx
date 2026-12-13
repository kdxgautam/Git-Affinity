import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { discardEvents, track } from "./analytics";
import { DeleteAccount, Feedback } from "./Feedback";
import Recommend, { Explore, type Me, type SimilarRequest } from "./Recommend";
import { ErrorNotice, FETCH_HEADERS, LanguageSelect, RepoCard, Skeleton, useApi, type Repo } from "./shared";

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

const EXAMPLES = [
  "voice AI agent framework",
  "detect leaked secrets before committing",
  "Rust database with a contributing guide",
  "postgres change data capture to kafka",
  "React component library for accessible UI",
];

const TABS = [
  { id: "search", label: "Search" },
  { id: "explore", label: "Explore" },
  { id: "recommend", label: "For You" },
] as const;
type Tab = (typeof TABS)[number]["id"];

const tabFromHash = (): Tab => TABS.find((t) => "#" + t.id === location.hash.split("?")[0])?.id ?? "search";

const signinFailed = new URLSearchParams(window.location.search).get("signin") === "failed";

export default function App() {
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState({ language: "", stars_min: "", license_id: "", days: "" });
  const searchHash = useRef("#search");
  const submitted = useRef("");
  const paging = useRef(false);
  const [meFailed, setMeFailed] = useState(false);
  const [sessionNotice, setSessionNotice] = useState("");
  const sessionChannel = useRef<BroadcastChannel | null>(null);
  const sessionMessage = useRef<HTMLParagraphElement>(null);
  const sessionCheck = useRef<AbortController | null>(null);
  const [expired, setExpired] = useState(false);
  const [stats, setStats] = useState<Stats | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [tab, setTab] = useState<Tab>(tabFromHash);
  const [similarRequest, setSimilarRequest] = useState<SimilarRequest | null>(null);
  const search = useApi<SearchResult>();
  const tabRefs = useRef<Record<Tab, HTMLButtonElement | null>>({ search: null, explore: null, recommend: null });

  const clearSession = useCallback(() => {
    sessionCheck.current?.abort();
    discardEvents();
    setMeFailed(false);
    setMe({ authenticated: false, login: null, avatar_url: null, preferences: null });
  }, []);

  const expire = useCallback(() => {
    clearSession();
    setExpired(true);
  }, [clearSession]);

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
      tab === "recommend" ? "For You" : tab === "explore" ? "Explore" : "Find open source worth contributing to";
    document.title = "GitAffinity — " + suffix;
    const robots = document.querySelector<HTMLMetaElement>('meta[name="robots"]');
    if (robots) robots.content = tab === "recommend" ? "noindex,nofollow" : "index,follow";
  }, [tab]);

  useEffect(() => {
    function onHash() {
      const tab = tabFromHash();
      setTab(tab);
      const hash = location.hash || "#search";
      if (tab !== "search" || hash === searchHash.current) return;
      const params = new URLSearchParams(hash.slice("#search?".length));
      const q = (params.get("q") ?? "").slice(0, 200);
      const restored = {
        language: params.get("language") ?? "",
        stars_min: params.get("stars_min") ?? "",
        license_id: params.get("license_id") ?? "",
        days: params.get("days") ?? "",
      };
      setFilters(restored);
      setQuery(q);
      searchHash.current = hash;
      if (q.trim().length >= 2) run(q, restored, false);
      else search.clear();
    }
    onHash();
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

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
    // Drop personalised state when returning from a cached page or signing out in another tab.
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

  function switchTab(t: Tab) {
    setTab(t);
    const hash = t === "search" ? searchHash.current : "#" + t;
    if (location.hash !== hash) history.pushState(null, "", hash);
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
    switchTab("explore");
    setSimilarRequest((prev) => ({ repo, n: (prev?.n ?? 0) + 1 }));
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
    const text = q.trim();
    if (text.length < 2) return;
    const params = new URLSearchParams({ q: text });
    for (const [key, value] of Object.entries(values)) if (value) params.set(key, value);
    if (push) {
      searchHash.current = "#search?" + params;
      if (location.hash !== searchHash.current) history.pushState(null, "", searchHash.current);
    }
    params.delete("days");
    if (["30", "90", "365"].includes(values.days)) {
      params.set("pushed_from", new Date(Date.now() - Number(values.days) * 86400000).toISOString());
    }
    params.set("limit", "18");
    submitted.current = params.toString();
    paging.current = false;
    void search.load("/api/search?" + params);
  }

  function filter(key: keyof typeof filters, value: string) {
    const next = { ...filters, [key]: value };
    setFilters(next);
    run(query, next);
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

  const count = results.length + (result?.exact_match ? 1 : 0);
  return (
    <div className="page">
      <header className="topbar">
        <div className="logo">
          <img src="/brand/gitaffinity-wordmark-dark.svg" alt="GitAffinity" width={150} height={32} />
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

      {sessionNotice && (
        <p className="notice small" role="status" ref={sessionMessage} tabIndex={-1}>
          {sessionNotice}
        </p>
      )}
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
          />
        )}
      </div>
      <div id="panel-explore" role="tabpanel" aria-labelledby="tab-explore" hidden={tab !== "explore"}>
        <Explore similarRequest={similarRequest} active={tab === "explore"} />
      </div>

      <div id="panel-search" role="tabpanel" aria-labelledby="tab-search" hidden={tab !== "search"}>
        <section className="hero">
          <h1>Find open-source projects worth contributing to</h1>
          <p className="sub">
            Discover repositories that match your skills, interests and GitHub activity.
            {stats
              ? ` Search ${stats.repositories.toLocaleString()} open-source projects from ${stats.organizations.toLocaleString()} organisations.`
              : ""}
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
            <LanguageSelect value={filters.language} onChange={(v) => filter("language", v)} />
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
            {search.loading ? "Searching…" : result && `${count} ${count === 1 ? "result" : "results"}`}
          </div>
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
              {empty && <div className="notice">No matching repositories. Try broader words or fewer filters.</div>}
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
      </div>

      <footer>
        <Feedback signedIn={me?.authenticated === true} />
        <a href="/privacy.html">Privacy Policy</a>
        <a href="/terms.html">Terms of Use</a>
        {me?.authenticated && me.login && (
          <DeleteAccount login={me.login} onExpired={expire} onDeleted={() => signedOut(true)} />
        )}
      </footer>
    </div>
  );
}
