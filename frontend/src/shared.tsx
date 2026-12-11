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
};

export const LANGUAGES = ["", "Python", "TypeScript", "JavaScript", "Go", "Rust", "Java", "C++", "C"];

export const RATE_LIMIT_MESSAGE = "You're searching quickly — please wait a minute.";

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

export function RepoCard({
  repo,
  badge,
  explanation,
  onSimilar,
}: {
  repo: Repo;
  badge?: string;
  explanation?: string;
  onSimilar?: (fullName: string) => void;
}) {
  const [owner, name] = repo.full_name.split("/");
  const pushed = timeAgo(repo.pushed_at);
  return (
    <a className="card" href={repo.url} target="_blank" rel="noopener noreferrer">
      <div className="card-head">
        <span className="repo-name">
          <span className="owner">{owner}/</span>
          {name}
        </span>
        {badge && <span className="badge">{badge}</span>}
      </div>
      <p className="desc">{repo.description ?? "No description provided."}</p>
      {explanation && <p className="explain">{explanation}</p>}
      {repo.topics.length > 0 && (
        <div className="topics">
          {repo.topics.slice(0, 6).map((t) => (
            <span key={t} className="topic">
              {t}
            </span>
          ))}
        </div>
      )}
      <div className="meta">
        {repo.language && <span className="lang">{repo.language}</span>}
        <span title="Stars">★ {fmt(repo.stars)}</span>
        <span title="Forks">⑂ {fmt(repo.forks)}</span>
        <span title="Open issues">◎ {fmt(repo.open_issues)}</span>
        {repo.license && <span>{repo.license}</span>}
        {pushed && <span>pushed {pushed}</span>}
        {onSimilar && (
          <button
            type="button"
            className="similar-btn"
            title={`Find repositories similar to ${repo.full_name}`}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onSimilar(repo.full_name);
            }}
          >
            Similar
          </button>
        )}
      </div>
    </a>
  );
}

/** Turn a non-OK response into a user-facing message, using a short `detail` if the API sent one. */
export async function errorMessage(r: Response): Promise<string> {
  const base =
    r.status === 404
      ? "GitHub user (or repository) not found."
      : r.status === 429
        ? RATE_LIMIT_MESSAGE
        : "Recommendations are unavailable right now. Please try again.";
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
