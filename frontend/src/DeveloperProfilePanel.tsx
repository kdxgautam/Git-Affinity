import { useId, useState, type FormEvent } from "react";
import { ErrorNotice, FETCH_HEADERS, errorMessage, timeAgo } from "./shared";

export type ProfileClaim = {
  value: string;
  basis: string;
  basis_label: string;
  source_count: number;
  evidence_ids: string[];
  evidence_urls: string[];
};

export type DeveloperProfile = {
  schema_version: string;
  corrections_version: number;
  source_mode: "deterministic" | "gemini_opt_in";
  as_of: string;
  history_complete: boolean;
  demonstrated_technologies: ProfileClaim[];
  project_technologies: ProfileClaim[];
  technical_domains: ProfileClaim[];
  current_interests: ProfileClaim[];
  emerging_interests: ProfileClaim[];
  contribution_experience: ProfileClaim[];
  learning_goals: ProfileClaim[];
  declared_skills: ProfileClaim[];
  dismissed_topics: string[];
  unknown_fields: string[];
  notes: string[];
};

export type SavedFeedbackItem = {
  repository_id: number;
  full_name: string;
  language: string | null;
  stars: number | null;
  action: "interested" | "not_interested" | "hide";
  updated_at: string | null;
};

export type EditablePrefs = {
  interests: string;
  languages: string[];
  topics: string[];
  added_interests: string[];
  learning_goals: string[];
  declared_skills: string[];
  dismissed_topics: string[];
  corrections_version?: number;
};

function safeUrl(url: string): string | null {
  return url.startsWith("https://github.com/") ? url : null;
}

function ClaimList({
  title,
  emptyText,
  claims,
  onDismiss,
}: {
  title: string;
  emptyText: string;
  claims: ProfileClaim[];
  onDismiss?: (value: string) => void;
}) {
  return (
    <section className="profile-card">
      <h3>{title}</h3>
      {claims.length === 0 ? (
        <p className="profile-empty">{emptyText}</p>
      ) : (
        <ul className="claim-list">
          {claims.map((c) => {
            const link = c.evidence_urls.map(safeUrl).find(Boolean) ?? null;
            return (
              <li key={`${c.basis}:${c.value}`} className="claim-item">
                <div className="claim-main">
                  {link ? (
                    <a href={link} target="_blank" rel="noopener noreferrer">
                      {c.value}
                    </a>
                  ) : (
                    <span>{c.value}</span>
                  )}
                  <span className="claim-basis">{c.basis_label}</span>
                </div>
                {onDismiss && (
                  <button
                    type="button"
                    className="claim-remove"
                    aria-label={`Dismiss ${c.value}`}
                    onClick={() => onDismiss(c.value)}
                  >
                    ×
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

const ACTION_LABEL: Record<SavedFeedbackItem["action"], string> = {
  interested: "Interested",
  not_interested: "Not interested",
  hide: "Hidden",
};

export default function DeveloperProfilePanel({
  profile,
  loading,
  error,
  refreshing,
  feedbackItems,
  addedInterests,
  onRefreshProfile,
  onSaveCorrections,
  onUndoFeedback,
  onRetry,
}: {
  profile: DeveloperProfile | null;
  loading: boolean;
  error: string | null;
  refreshing: boolean;
  feedbackItems: SavedFeedbackItem[];
  addedInterests: string[];
  onRefreshProfile: () => void;
  onSaveCorrections: (patch: Partial<EditablePrefs>, message: string) => Promise<boolean>;
  onUndoFeedback: (repositoryId: number, fullName: string) => Promise<void>;
  onRetry: () => void;
}) {
  const goalInputId = useId();
  const skillInputId = useId();
  const interestInputId = useId();
  const [newGoal, setNewGoal] = useState("");
  const [newSkill, setNewSkill] = useState("");
  const [newInterest, setNewInterest] = useState("");
  const [open, setOpen] = useState(false);

  async function addChip(
    e: FormEvent,
    field: "learning_goals" | "declared_skills" | "added_interests",
    value: string,
    clear: () => void,
    label: string,
  ) {
    e.preventDefault();
    const trimmed = value.trim();
    if (!trimmed || !profile) return;
    const existing =
      field === "learning_goals"
        ? profile.learning_goals.map((c) => c.value)
        : field === "declared_skills"
          ? profile.declared_skills.map((c) => c.value)
          : addedInterests;
    if (existing.some((x) => x.toLowerCase() === trimmed.toLowerCase())) {
      clear();
      return;
    }
    const ok = await onSaveCorrections({ [field]: [...existing, trimmed] }, `Added ${label}.`);
    if (ok) clear();
  }

  async function dismissValue(value: string) {
    if (!profile) return;
    if (profile.dismissed_topics.some((t) => t.toLowerCase() === value.toLowerCase())) return;
    await onSaveCorrections(
      { dismissed_topics: [...profile.dismissed_topics, value] },
      `Dismissed “${value}”.`,
    );
  }

  async function restoreDismissed(value: string) {
    if (!profile) return;
    await onSaveCorrections(
      { dismissed_topics: profile.dismissed_topics.filter((t) => t !== value) },
      `Restored “${value}”.`,
    );
  }

  async function removeGoalOrSkill(field: "learning_goals" | "declared_skills", value: string) {
    if (!profile) return;
    const current =
      field === "learning_goals"
        ? profile.learning_goals.map((c) => c.value)
        : profile.declared_skills.map((c) => c.value);
    await onSaveCorrections({ [field]: current.filter((x) => x !== value) }, `Removed “${value}”.`);
  }

  const panelId = useId();
  return (
    <section
      className={open ? "dev-profile dev-profile-open" : "dev-profile"}
      aria-labelledby="dev-profile-heading"
    >
      <div className="dev-profile-head">
        <div className="dev-profile-meta">
          <span className="dev-profile-dot" aria-hidden="true" />
          <h2 id="dev-profile-heading">Developer profile</h2>
          <p className="profile-sub">
            {profile
              ? `Synced ${timeAgo(profile.as_of) ?? "just now"} · public GitHub activity & edits`
              : "Grounded in your public GitHub activity and explicit edits."}
          </p>
        </div>
        <div className="row dev-profile-actions">
          <button
            type="button"
            className="pill-btn"
            aria-expanded={open}
            aria-controls={panelId}
            onClick={() => setOpen((v) => !v)}
          >
            {open ? "Hide profile" : "View & edit profile"}
          </button>
          <button
            type="button"
            className="pill-btn"
            disabled={refreshing || loading}
            onClick={onRefreshProfile}
          >
            {refreshing ? "Refreshing…" : "Refresh profile"}
          </button>
        </div>
      </div>

      {error && <ErrorNotice message={error} onRetry={onRetry} />}

      <div id={panelId} hidden={!open}>
        {loading && !profile && <p role="status">Loading developer profile…</p>}
        {profile && (
          <>
            {profile.notes.map((n) => (
              <p key={n} className="notice small">
                {n}
              </p>
            ))}

            <div className="profile-grid">
              <ClaimList
                title="Demonstrated technologies"
                emptyText="Unverified — requires public merged pull requests changing source files. Owned repos and stars never prove proficiency."
                claims={profile.demonstrated_technologies}
              />
              <ClaimList
                title="Technical domains"
                emptyText="No public repository domains recorded yet."
                claims={profile.technical_domains}
                onDismiss={(v) => void dismissValue(v)}
              />
              <ClaimList
                title="Current interests"
                emptyText="No interests recorded yet. Add one below."
                claims={profile.current_interests}
                onDismiss={(v) => void dismissValue(v)}
              />
              <ClaimList
                title="Emerging interests"
                emptyText={
                  profile.history_complete
                    ? "No newly emerging topics detected yet."
                    : "History is incomplete, so emerging interests are left blank."
                }
                claims={profile.emerging_interests}
                onDismiss={(v) => void dismissValue(v)}
              />
              <ClaimList
                title="Contribution experience"
                emptyText="No verified public merged pull requests found in the current snapshot."
                claims={profile.contribution_experience}
              />
              <ClaimList
                title="Learning goals"
                emptyText="No learning goals declared yet. Add goals below to guide Learn something new."
                claims={profile.learning_goals}
                onDismiss={(v) => void removeGoalOrSkill("learning_goals", v)}
              />
            </div>

            {profile.project_technologies.length > 0 && (
              <section className="profile-card profile-wide">
                <h3>Owned repository metadata (not verified proficiency)</h3>
                <ul className="chips">
                  {profile.project_technologies.map((c) => (
                    <li key={c.value} className="chip">
                      {c.value}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <div className="profile-editors">
              <form
                className="inline-add"
                onSubmit={(e) =>
                  void addChip(e, "learning_goals", newGoal, () => setNewGoal(""), "learning goal")
                }
              >
                <label htmlFor={goalInputId}>Add learning goal</label>
                <div className="inline-row">
                  <input
                    id={goalInputId}
                    value={newGoal}
                    maxLength={60}
                    onChange={(e) => setNewGoal(e.target.value)}
                    placeholder="e.g., GraphRAG, MCP, FFmpeg"
                  />
                  <button type="submit" className="pill-btn" disabled={!newGoal.trim()}>
                    Add goal
                  </button>
                </div>
              </form>

              <form
                className="inline-add"
                onSubmit={(e) =>
                  void addChip(e, "added_interests", newInterest, () => setNewInterest(""), "interest")
                }
              >
                <label htmlFor={interestInputId}>Add interest</label>
                <div className="inline-row">
                  <input
                    id={interestInputId}
                    value={newInterest}
                    maxLength={50}
                    onChange={(e) => setNewInterest(e.target.value)}
                    placeholder="e.g., voice-ai, databases"
                  />
                  <button type="submit" className="pill-btn" disabled={!newInterest.trim()}>
                    Add interest
                  </button>
                </div>
              </form>

              <form
                className="inline-add"
                onSubmit={(e) =>
                  void addChip(
                    e,
                    "declared_skills",
                    newSkill,
                    () => setNewSkill(""),
                    "self-declared skill",
                  )
                }
              >
                <label htmlFor={skillInputId}>Add self-declared skill</label>
                <div className="inline-row">
                  <input
                    id={skillInputId}
                    value={newSkill}
                    maxLength={40}
                    onChange={(e) => setNewSkill(e.target.value)}
                    placeholder="e.g., Python, PostgreSQL"
                  />
                  <button type="submit" className="pill-btn" disabled={!newSkill.trim()}>
                    Add skill
                  </button>
                </div>
              </form>
            </div>

            {profile.declared_skills.length > 0 && (
              <section className="profile-card profile-wide">
                <h3>Self-declared skills (not PR-verified)</h3>
                <ul className="chips">
                  {profile.declared_skills.map((s) => (
                    <li key={s.value} className="chip editable-chip">
                      <span>{s.value}</span>
                      <button
                        type="button"
                        className="claim-remove"
                        aria-label={`Remove skill ${s.value}`}
                        onClick={() => void removeGoalOrSkill("declared_skills", s.value)}
                      >
                        ×
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {profile.dismissed_topics.length > 0 && (
              <section className="profile-card profile-wide">
                <h3>Dismissed topics (kept out across refreshes)</h3>
                <ul className="chips">
                  {profile.dismissed_topics.map((t) => (
                    <li key={t} className="chip editable-chip">
                      <span>{t}</span>
                      <button
                        type="button"
                        className="claim-remove"
                        aria-label={`Restore dismissed topic ${t}`}
                        onClick={() => void restoreDismissed(t)}
                      >
                        Undo
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {feedbackItems.length > 0 && (
              <section className="profile-card profile-wide">
                <h3>Your saved feedback</h3>
                <ul className="claim-list">
                  {feedbackItems.map((item) => (
                    <li key={item.repository_id} className="claim-item">
                      <div className="claim-main">
                        <span>{item.full_name}</span>
                        <span className="claim-basis">
                          {ACTION_LABEL[item.action]}
                          {item.language ? ` · ${item.language}` : ""}
                        </span>
                      </div>
                      <button
                        type="button"
                        className="pill-btn"
                        aria-label={`Undo ${ACTION_LABEL[item.action]} for ${item.full_name}`}
                        onClick={() => void onUndoFeedback(item.repository_id, item.full_name)}
                      >
                        Undo
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </>
        )}
      </div>
    </section>
  );
}

export async function undoFeedbackRequest(repositoryId: number): Promise<string | null> {
  try {
    const r = await fetch(`/api/recommendations/feedback/${repositoryId}`, {
      method: "DELETE",
      credentials: "same-origin",
      headers: FETCH_HEADERS,
    });
    if (r.status === 401) return "UNAUTH";
    if (!r.ok) return await errorMessage(r);
    return null;
  } catch {
    return "Could not undo your feedback. Please try again.";
  }
}
