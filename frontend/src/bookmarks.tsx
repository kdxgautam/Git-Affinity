import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ErrorNotice, FETCH_HEADERS, RepoCard, Skeleton, errorMessage, type Repo } from "./shared";

const DEFAULT_LIMIT = 20;

type BookmarksResponse = {
  items: Repo[];
  count: number;
  limit: number;
};

type BookmarkMutation = {
  saved: boolean;
  repository_id: number;
  count: number;
  limit: number;
};

type BookmarksContextValue = {
  enabled: boolean;
  items: Repo[];
  count: number;
  limit: number;
  loading: boolean;
  error: string | null;
  notice: string | null;
  isSaved: (repoId: number) => boolean;
  isPending: (repoId: number) => boolean;
  toggle: (repo: Repo) => Promise<void>;
  reload: () => void;
  dismissNotice: () => void;
};

const EMPTY_CONTEXT: BookmarksContextValue = {
  enabled: false,
  items: [],
  count: 0,
  limit: DEFAULT_LIMIT,
  loading: false,
  error: null,
  notice: null,
  isSaved: () => false,
  isPending: () => false,
  toggle: async () => {},
  reload: () => {},
  dismissNotice: () => {},
};

const BookmarksContext = createContext<BookmarksContextValue>(EMPTY_CONTEXT);

export function useBookmarks(): BookmarksContextValue {
  return useContext(BookmarksContext);
}

export function BookmarksProvider({
  signedIn,
  onExpired,
  children,
}: {
  signedIn: boolean;
  onExpired: () => void;
  children: ReactNode;
}) {
  const [items, setItems] = useState<Repo[]>([]);
  const [count, setCount] = useState(0);
  const [limit, setLimit] = useState(DEFAULT_LIMIT);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pendingIds, setPendingIds] = useState<Set<number>>(() => new Set());
  const loadCtrl = useRef<AbortController | null>(null);
  const pendingRef = useRef<Set<number>>(new Set());

  const load = useCallback(async () => {
    loadCtrl.current?.abort();
    const ctrl = new AbortController();
    loadCtrl.current = ctrl;
    setLoading(true);
    setError(null);
    try {
      const r = await fetch("/api/me/bookmarks", { credentials: "same-origin", signal: ctrl.signal });
      if (r.status === 401) {
        if (!ctrl.signal.aborted) onExpired();
        return;
      }
      if (!r.ok) throw new Error(await errorMessage(r));
      const data = (await r.json()) as BookmarksResponse;
      if (ctrl.signal.aborted) return;
      setItems(data.items ?? []);
      setCount(typeof data.count === "number" ? data.count : (data.items?.length ?? 0));
      setLimit(typeof data.limit === "number" ? data.limit : DEFAULT_LIMIT);
    } catch (e) {
      if ((e as Error).name === "AbortError" || ctrl.signal.aborted) return;
      setError((e as Error).message || "Could not load saved repositories.");
    } finally {
      if (loadCtrl.current === ctrl) setLoading(false);
    }
  }, [onExpired]);

  useEffect(() => {
    if (!signedIn) {
      loadCtrl.current?.abort();
      loadCtrl.current = null;
      pendingRef.current.clear();
      setItems([]);
      setCount(0);
      setLimit(DEFAULT_LIMIT);
      setLoading(false);
      setError(null);
      setNotice(null);
      setPendingIds(new Set());
      return;
    }
    void load();
    return () => {
      loadCtrl.current?.abort();
    };
  }, [signedIn, load]);

  const savedIds = useMemo(() => new Set(items.map((r) => r.id)), [items]);

  const toggle = useCallback(
    async (repo: Repo) => {
      if (!signedIn || pendingRef.current.has(repo.id)) return;
      const currentlySaved = savedIds.has(repo.id);
      pendingRef.current.add(repo.id);
      setPendingIds(new Set(pendingRef.current));
      setNotice(null);
      try {
        const r = await fetch(`/api/me/bookmarks/${repo.id}`, {
          method: currentlySaved ? "DELETE" : "PUT",
          headers: FETCH_HEADERS,
          credentials: "same-origin",
        });
        if (r.status === 401) {
          onExpired();
          return;
        }
        if (r.status === 409) {
          let message = `Bookmark limit reached (${limit}/${limit}). Remove a saved repository to add another.`;
          try {
            const body = (await r.json()) as { detail?: unknown };
            if (typeof body.detail === "string" && body.detail.trim()) message = body.detail;
          } catch {
            /* ignore non-JSON body */
          }
          setNotice(message);
          return;
        }
        if (!r.ok) {
          setNotice(await errorMessage(r));
          return;
        }
        const data = (await r.json()) as BookmarkMutation;
        setLimit(typeof data.limit === "number" ? data.limit : DEFAULT_LIMIT);
        setCount(typeof data.count === "number" ? data.count : 0);
        setItems((prev) => {
          if (data.saved) {
            return [repo, ...prev.filter((item) => item.id !== repo.id)];
          }
          return prev.filter((item) => item.id !== repo.id);
        });
      } catch {
        setNotice("Can't reach the server. Check your connection and try again.");
      } finally {
        pendingRef.current.delete(repo.id);
        setPendingIds(new Set(pendingRef.current));
      }
    },
    [signedIn, savedIds, limit, onExpired],
  );

  const dismissNotice = useCallback(() => setNotice(null), []);
  const reload = useCallback(() => {
    if (signedIn) void load();
  }, [signedIn, load]);

  const value = useMemo<BookmarksContextValue>(
    () => ({
      enabled: signedIn,
      items,
      count,
      limit,
      loading,
      error,
      notice,
      isSaved: (repoId: number) => savedIds.has(repoId),
      isPending: (repoId: number) => pendingIds.has(repoId),
      toggle,
      reload,
      dismissNotice,
    }),
    [signedIn, items, count, limit, loading, error, notice, savedIds, pendingIds, toggle, reload, dismissNotice],
  );

  return <BookmarksContext.Provider value={value}>{children}</BookmarksContext.Provider>;
}

export function SavedTabCount() {
  const { enabled, count } = useBookmarks();
  if (!enabled || count === 0) return null;
  return (
    <>
      {" "}
      <span className="tab-count">{count}</span>
    </>
  );
}

export function BookmarkNotice() {
  const { notice, dismissNotice } = useBookmarks();
  if (!notice) return null;
  return (
    <div className="notice small bookmark-notice" role="status">
      <span>{notice}</span>
      <button type="button" className="pill-btn" onClick={dismissNotice}>
        Dismiss
      </button>
    </div>
  );
}

export function SavedPanel({
  signedIn,
  signinAvailable,
  onSimilar,
  onBrowseHome,
}: {
  signedIn: boolean;
  signinAvailable: boolean;
  onSimilar: (fullName: string) => void;
  onBrowseHome: () => void;
}) {
  const { items, count, limit, loading, error, reload } = useBookmarks();

  if (!signedIn) {
    return (
      <section className="saved-section">
        <div className="saved-empty">
          <h2>Saved repositories</h2>
          <p className="sub">Sign in with GitHub to save up to 20 repositories and revisit them anytime.</p>
          {signinAvailable && (
            <a className="pill-btn primary-cta" href="/auth/github/login">
              Sign in with GitHub
            </a>
          )}
        </div>
      </section>
    );
  }

  return (
    <section className="saved-section">
      <div className="saved-head">
        <div>
          <h2>Saved repositories</h2>
          <p className="sub">Bookmark projects you want to explore or contribute to later.</p>
        </div>
        <span className="saved-counter" aria-label={`${count} of ${limit} bookmarks used`}>
          {count} / {limit} saved
        </span>
      </div>
      {loading && items.length === 0 && <Skeleton count={3} />}
      {error && <ErrorNotice message={error} onRetry={reload} />}
      {!loading && !error && items.length === 0 && (
        <div className="saved-empty">
          <p className="sub">You haven&apos;t saved any repositories yet.</p>
          <button type="button" className="pill-btn" onClick={onBrowseHome}>
            Explore repositories
          </button>
        </div>
      )}
      {items.length > 0 && (
        <div className="grid">
          {items.map((r) => (
            <RepoCard key={r.id} repo={r} onSimilar={onSimilar} />
          ))}
        </div>
      )}
    </section>
  );
}
