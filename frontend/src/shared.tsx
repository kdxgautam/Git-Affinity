import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { track } from "./analytics";
import { useBookmarks } from "./bookmarks";

export type Explanation = {
  text: string;
  similar_to: { full_name: string; relation: "starred" | "owned"; similarity: number }[];
  shared_topics: string[];
  language_match: boolean;
};

export type ContributionPolicy = {
  policy_version: string;
  status: "open" | "restricted" | "closed" | "unknown";
  has_contributing_heading: boolean;
  external_merged_prs_90d: number | null;
  distinct_external_authors_90d: number | null;
  maintainer_last_active_at: string | null;
  verified_at: string | null;
};

export type Repo = {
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
  explanation?: Explanation | null;
  contribution_policy?: ContributionPolicy | null;
  feedback_action?: "interested" | "not_interested" | "hide" | null;
  section?: string | null;
};

export const LANGUAGES = ["", "Python", "TypeScript", "JavaScript", "Go", "Rust", "Java", "C++", "C"];

export const RATE_LIMIT_MESSAGE = "Too many requests — please wait a minute.";
const NETWORK_MESSAGE = "Can't reach the server. Check your connection and try again.";

/** Header required by the backend's CSRF check on state-changing requests. */
export const FETCH_HEADERS = { "X-Requested-With": "fetch" };

export function timeAgo(iso: string | null): string | null {
  if (!iso) return null;
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days < 1) return "today";
  if (days < 30) return `${days}d ago`;
  if (days < 365) return `${Math.floor(days / 30)}mo ago`;
  return `${Math.floor(days / 365)}y ago`;
}

export function fmt(n: number | null): string {
  if (n === null) return "–";
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}

/** Turn a non-OK response into a user-facing message, using a short `detail` if the API sent one. */
export async function errorMessage(r: Response): Promise<string> {
  const base =
    r.status === 401
      ? "Your session has expired. Please sign in again."
      : r.status === 404
        ? "GitHub user (or repository) not found."
        : r.status === 429
          ? RATE_LIMIT_MESSAGE
          : r.status === 503
            ? "This service is temporarily unavailable. Please try again in a moment."
            : "Something went wrong. Please try again.";
  try {
    const body = (await r.json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail.length > 0 && body.detail.length <= 160) {
      return `${base} (${body.detail})`;
    }
  } catch {
    /* non-JSON body */
  }
  return base;
}

type ApiState<T> = { data: T | null; error: string | null; loading: boolean };

/** Fetch JSON with abort-previous semantics, shared loading/error state and retry. */
export function useApi<T>(onUnauthorized?: () => void) {
  const [state, setState] = useState<ApiState<T>>({ data: null, error: null, loading: false });
  const controller = useRef<AbortController | null>(null);
  const last = useRef("");
  const mergeLast = useRef<((page: T) => T) | undefined>(undefined);

  /** `silent` keeps current data visible and ignores failures (used for background refreshes). */
  const load = useCallback(
    async (url: string, silent = false, merge?: (page: T) => T): Promise<boolean> => {
      controller.current?.abort();
      const ctrl = new AbortController();
      controller.current = ctrl;
      last.current = url;
      mergeLast.current = merge;
      if (!silent) setState((s) => ({ ...s, loading: true, error: null }));
      try {
        const r = await fetch(url, { signal: ctrl.signal });
        if (r.status === 401 && controller.current === ctrl) onUnauthorized?.();
        if (!r.ok) throw new Error(await errorMessage(r));
        const data = (await r.json()) as T;
        if (controller.current !== ctrl) return false;
        setState({ data: merge ? merge(data) : data, error: null, loading: false });
        return true;
      } catch (e) {
        if ((e as Error).name === "AbortError" || controller.current !== ctrl) return false;
        const error = e instanceof TypeError ? NETWORK_MESSAGE : (e as Error).message;
        setState((s) => (silent ? s : { data: merge ? s.data : null, error, loading: false }));
        return false;
      }
    },
    [onUnauthorized],
  );

  const retry = useCallback(() => void load(last.current, false, mergeLast.current), [load]);
  const clear = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
    mergeLast.current = undefined;
    setState({ data: null, error: null, loading: false });
  }, []);
  const fail = useCallback((error: string) => {
    controller.current?.abort();
    setState({ data: null, error, loading: false });
  }, []);

  return {
    ...state,
    load,
    retry,
    clear,
    fail,
  };
}

export function LanguageSelect({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label="Language filter">
      {LANGUAGES.map((l) => (
        <option key={l} value={l}>
          {l || "Any language"}
        </option>
      ))}
    </select>
  );
}

export function ErrorNotice({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="notice error" role="alert">
      <span>{message}</span>
      {onRetry && (
        <button type="button" className="pill-btn" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

/** Placeholder cards shown while results load. */
export function Skeleton({ count = 6 }: { count?: number }) {
  return (
    <div className="grid" aria-hidden="true">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="card skeleton">
          <span />
          <span />
          <span />
        </div>
      ))}
    </div>
  );
}

type ContributionGuide = {
  readme_status: "present" | "missing" | "not_fetched" | "truncated";
  sections: { title: string; excerpt: string }[];
};

// Repository links always stay on GitHub, even if a feed contains an unexpected URL.
function repositoryUrl(repo: Repo) {
  return "https://github.com/" + repo.full_name.split("/").map(encodeURIComponent).join("/");
}

function ContributionButton({ repo }: { repo: Repo }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();
  const guide = useApi<ContributionGuide>();
  const base = repositoryUrl(repo);
  const issues = base + "/issues?q=";
  const issueLinks = [
    ["Good first issues", 'is:issue is:open label:"good first issue"', "good_first_issue"],
    ["Help wanted", 'is:issue is:open label:"help wanted"', "help_wanted"],
    ["All open issues", "is:issue is:open"],
  ] as const;

  function open() {
    track("contribution_open", repo.id);
    dialog.current?.showModal();
    if (!guide.data && !guide.loading) void guide.load(`/api/repositories/${repo.id}/contributing`);
  }

  return (
    <>
      <button
        className="pill-btn"
        type="button"
        aria-haspopup="dialog"
        aria-label={`How to contribute to ${repo.full_name}`}
        onClick={open}
      >
        How to contribute
      </button>
      <dialog className="guide" ref={dialog} aria-labelledby={heading}>
        <div className="guide-header">
          <h2 id={heading}>
            How to contribute to <span>{repo.full_name}</span>
          </h2>
          <button type="button" className="pill-btn" onClick={() => dialog.current?.close()}>
            Close
          </button>
        </div>
        <section>
          <h3>Find an issue</h3>
          <p>Search open issues on GitHub. Some projects use different labels.</p>
          <div className="row">
            {issueLinks.map(([label, query, event]) => (
              <a
                key={label}
                className="pill-btn"
                href={issues + encodeURIComponent(query)}
                onClick={() => {
                  if (event) track(event, repo.id);
                }}
                target="_blank"
                rel="noopener noreferrer"
              >
                {label}
              </a>
            ))}
          </div>
        </section>
        <section aria-busy={guide.loading}>
          <h3>From the README</h3>
          {guide.loading && <p role="status">Looking for instructions…</p>}
          {guide.error && <ErrorNotice message={guide.error} onRetry={guide.retry} />}
          {guide.data && (
            <>
              {guide.data.sections.map(({ title, excerpt }, i) => (
                <details key={i} open={i === 0}>
                  <summary>{title}</summary>
                  <blockquote>{excerpt}</blockquote>
                </details>
              ))}
              {!guide.data.sections.length && (
                <p>
                  {["missing", "not_fetched"].includes(guide.data.readme_status)
                    ? "We don’t have a README for this project yet."
                    : "We couldn’t find contribution or setup instructions in the saved README."}
                </p>
              )}
              {guide.data.readme_status === "truncated" && <p>Only part of the README was indexed.</p>}
            </>
          )}
          <a href={base + "#readme"} target="_blank" rel="noopener noreferrer">
            View repository on GitHub ↗
          </a>
        </section>
      </dialog>
    </>
  );
}

const LANG_COLORS: Record<string, string> = {
  python: "#3572a5",
  rust: "#dea584",
  typescript: "#3178c6",
  javascript: "#d4a72c",
  go: "#00add8",
  c: "#555555",
  "c++": "#f34b7d",
  java: "#b07219",
  ruby: "#cc342d",
  shell: "#4d9e4d",
};

function langKey(language: string | null): string {
  const k = (language ?? "").toLowerCase();
  if (k === "python" || k === "rust" || k === "typescript" || k === "javascript" || k === "go") return k;
  return "other";
}

export function RepoCard({
  repo,
  badge,
  recommendationPosition,
  attribution,
  children,
  onSimilar,
}: {
  repo: Repo;
  badge?: string;
  recommendationPosition?: number;
  attribution?: { variant?: string | null; feature_snapshot?: string | null; section?: string | null };
  children?: ReactNode;
  onSimilar?: (fullName: string) => void;
}) {
  const card = useRef<HTMLElement>(null);
  const bookmarks = useBookmarks();
  const isSaved = bookmarks.isSaved(repo.id);
  const savePending = bookmarks.isPending(repo.id);
  useEffect(() => {
    if (!recommendationPosition || !card.current || !("IntersectionObserver" in window)) return;
    const node = card.current;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.intersectionRatio >= 0.5 && !document.hidden) {
          track("recommendation_impression", repo.id, recommendationPosition, attribution);
          cleanup();
        }
      },
      { threshold: 0.5 },
    );
    const observe = () => {
      if (document.hidden) observer.disconnect();
      else observer.observe(node);
    };
    function cleanup() {
      observer.disconnect();
      document.removeEventListener("visibilitychange", observe);
    }
    document.addEventListener("visibilitychange", observe);
    observe();
    return cleanup;
  }, [repo, recommendationPosition, attribution?.variant, attribution?.feature_snapshot, attribution?.section]);

  function clicked() {
    track("repository_click", repo.id);
    if (recommendationPosition) {
      track("recommendation_click", repo.id, recommendationPosition, attribution);
    }
  }
  const [owner, name] = repo.full_name.split("/");
  const initials = (owner ?? "?").slice(0, 2).toUpperCase();
  const lk = langKey(repo.language);
  const dotColor = LANG_COLORS[(repo.language ?? "").toLowerCase()] ?? "#6b7280";
  const pushed = timeAgo(repo.pushed_at);
  const ex = repo.explanation;
  const shared = new Set(ex?.shared_topics ?? []);
  // Shared topics first so they are not cut off by the slice.
  const topics = [...repo.topics].sort((a, b) => Number(shared.has(b)) - Number(shared.has(a))).slice(0, 4);
  return (
    <article ref={card} className={badge ? "card featured" : "card"} data-lang={lk}>
      <div className="card-tile">
        <div className="card-head">
          <div className="card-title-group">
            <span className="org-badge" aria-hidden="true">
              {initials}
            </span>
            <h3 className="repo-name">
              <a
                className="stretched"
                href={repositoryUrl(repo)}
                onClick={clicked}
                onAuxClick={(e) => {
                  if (e.button === 1) clicked();
                }}
                target="_blank"
                rel="noopener noreferrer"
              >
                <span className="owner">{owner}/</span>
                {name}
              </a>
            </h3>
          </div>
          {badge && <span className="badge">{badge}</span>}
          {!badge && repo.contribution_policy && repo.contribution_policy.status !== "unknown" && (
            <span
              className={`policy-pill policy-${repo.contribution_policy.status}`}
              title={
                repo.contribution_policy.status === "open"
                  ? "The project's contributing guide invites outside contributions."
                  : "The project's contributing guide limits outside contributions."
              }
            >
              {repo.contribution_policy.status === "open"
                ? "Welcomes contributors"
                : repo.contribution_policy.status === "restricted"
                  ? "Contributions restricted"
                  : "Not accepting contributions"}
              {typeof repo.contribution_policy.external_merged_prs_90d === "number" &&
                ` · ${repo.contribution_policy.external_merged_prs_90d} outside PRs (90d)`}
            </span>
          )}
        </div>
        <p className="desc">{repo.description ?? "No description provided."}</p>
        {topics.length > 0 && (
          <ul className="topics" aria-label="Topics">
            {topics.map((t) => (
              <li key={t} className={shared.has(t) ? "topic shared" : "topic"}>
                {shared.has(t) && <span aria-hidden="true">✓ </span>}
                {t}
                {shared.has(t) && <span className="sr-only"> (matches your topics)</span>}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="card-body">
        {ex && (
          <p className="explain">
            {ex.similar_to.length > 0 ? (
              <>
                Because you{" "}
                {ex.similar_to.slice(0, 2).map((s, i) => (
                  <span key={s.full_name}>
                    {i > 0 && " and "}
                    {s.relation === "owned" ? "own" : "starred"} <b>{s.full_name}</b>
                  </span>
                ))}
              </>
            ) : (
              ex.text
            )}
          </p>
        )}
        <div className="meta">
          {repo.language && (
            <span className={ex?.language_match ? "lang match" : "lang"}>
              <span className="lang-dot" style={{ background: dotColor }} aria-hidden="true" />
              {repo.language}
              {ex?.language_match && (
                <>
                  <span aria-hidden="true"> ✓</span>
                  <span className="sr-only"> (matches your languages)</span>
                </>
              )}
            </span>
          )}
          <span title="Stars">
            <span aria-hidden="true">★</span> {fmt(repo.stars)}
            <span className="sr-only"> stars</span>
          </span>
          <span title="Forks">
            <span aria-hidden="true">⑂</span> {fmt(repo.forks)}
            <span className="sr-only"> forks</span>
          </span>
          <span title="Open issues">
            <span aria-hidden="true">◎</span> {fmt(repo.open_issues)}
            <span className="sr-only"> open issues</span>
          </span>
          {repo.license && <span>{repo.license}</span>}
          {pushed && <span>pushed {pushed}</span>}
        </div>
        <div className="card-actions">
          <ContributionButton key={repo.id} repo={repo} />
          {onSimilar && (
            <button
              type="button"
              className="pill-btn similar-btn"
              aria-label={`Find repositories similar to ${repo.full_name}`}
              onClick={() => onSimilar(repo.full_name)}
            >
              Similar
            </button>
          )}
          {bookmarks.enabled && (
            <button
              type="button"
              className={isSaved ? "pill-btn save-btn saved" : "pill-btn save-btn"}
              aria-pressed={isSaved}
              aria-label={isSaved ? `Remove ${repo.full_name} from saved` : `Save ${repo.full_name}`}
              disabled={savePending}
              onClick={() => void bookmarks.toggle(repo)}
            >
              <svg
                viewBox="0 0 24 24"
                width="14"
                height="14"
                fill={isSaved ? "currentColor" : "none"}
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
              </svg>
              {isSaved ? "Saved" : "Save"}
            </button>
          )}
          {children && <div className="card-feedback">{children}</div>}
        </div>
      </div>
    </article>
  );
}
