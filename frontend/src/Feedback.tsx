import { useEffect, useRef, useState, type FormEvent } from "react";
import { ErrorNotice, FETCH_HEADERS, errorMessage } from "./shared";

export function Feedback({ signedIn }: { signedIn: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!signedIn) {
      dialog.current?.querySelector("form")?.reset();
      setError("");
    }
  }, [signedIn]);

  useEffect(() => {
    if (new URLSearchParams(location.search).get("feedback") === "1") {
      dialog.current?.showModal();
      history.replaceState(null, "", "/" + location.hash);
    }
  }, []);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (sending) return;
    const data = new FormData(e.currentTarget);
    const message = String(data.get("message")).trim();
    if (message.length < 5) {
      setError("Please enter at least five characters.");
      return;
    }
    setSending(true);
    setError("");
    try {
      const response = await fetch("/api/feedback", {
        method: "POST",
        headers: { ...FETCH_HEADERS, "Content-Type": "application/json" },
        body: JSON.stringify({ category: data.get("category"), message }),
      });
      if (!response.ok) setError(await errorMessage(response));
      else setSent(true);
    } catch {
      setError("Could not send your message. Check your connection and try again.");
    } finally {
      setSending(false);
    }
  }

  return (
    <>
      <button type="button" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}>
        Contact &amp; feedback
      </button>
      <dialog
        className="guide feedback"
        aria-labelledby="feedback-heading"
        ref={dialog}
        onClose={() => {
          if (sent) setSent(false);
        }}
      >
        <div className="guide-header">
          <h2 id="feedback-heading">Contact &amp; feedback</h2>
          <button type="button" className="pill-btn" onClick={() => dialog.current?.close()}>
            Close
          </button>
        </div>
        {sent ? (
          <p role="status">Thanks for helping improve GitAffinity. Your feedback has been sent.</p>
        ) : (
          <form className="interests" onSubmit={submit}>
            <p>
              Your message goes privately to the{" "}
              <a href="https://github.com/kdxgautam" target="_blank" rel="noopener noreferrer">
                project maintainer
              </a>
              . {signedIn ? "Sign out first to send it anonymously." : "No sign-in required."}
            </p>
            <label htmlFor="feedback-type">What’s this about?</label>
            <select id="feedback-type" name="category" disabled={sending}>
              <option value="general">General suggestion or question</option>
              <option value="bug">Bug report</option>
              <option value="feature">Feature request</option>
              <option value="search">Search relevance</option>
              <option value="recommendation">Recommendation quality</option>
            </select>
            <label htmlFor="feedback-message">Message</label>
            <textarea
              id="feedback-message"
              name="message"
              rows={5}
              required
              minLength={5}
              maxLength={2000}
              aria-describedby="feedback-help"
              disabled={sending}
            />
            <p id="feedback-help">Use 5–2,000 characters. Leave out credentials and private details.</p>
            {error && <ErrorNotice message={error} />}
            <button className="primary" disabled={sending}>
              {sending ? "Sending…" : "Send feedback"}
            </button>
          </form>
        )}
      </dialog>
    </>
  );
}

export function DeleteAccount({
  login,
  onDeleted,
  onExpired,
}: {
  login: string;
  onDeleted: () => void;
  onExpired: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  async function confirm() {
    setPending(true);
    setError("");
    try {
      const session = await fetch("/api/me", { cache: "no-store" });
      if (!session.ok) {
        setError(await errorMessage(session));
        return;
      }
      if ((await session.json()).login !== login) {
        onExpired();
        return;
      }
      const response = await fetch("/api/me", {
        method: "DELETE",
        headers: { ...FETCH_HEADERS, "X-Confirm-Login": login },
      });
      if (response.status === 401) onExpired();
      else if (!response.ok) setError(await errorMessage(response));
      else onDeleted();
    } catch {
      setError("Could not confirm deletion. Please check your connection and try again.");
    } finally {
      setPending(false);
    }
  }

  return (
    <>
      <button type="button" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}>
        Delete my data
      </button>
      <dialog
        className="guide feedback"
        ref={dialog}
        aria-labelledby="delete-heading"
        onCancel={(e) => {
          if (pending) e.preventDefault();
        }}
      >
        <h2 id="delete-heading">Delete your GitAffinity data?</h2>
        <p>
          This permanently removes preferences, cached activity, background jobs, linked feedback and analytics for @
          {login}. You’ll be signed out on all devices.
        </p>
        <p>Your GitHub account and shared public repository data are unaffected.</p>
        {error && <ErrorNotice message={error} />}
        <div className="row">
          <button type="button" className="pill-btn" disabled={pending} onClick={() => dialog.current?.close()}>
            Cancel
          </button>
          <button type="button" className="pill-btn danger" disabled={pending} onClick={confirm}>
            {pending ? "Deleting…" : "Permanently delete my data"}
          </button>
        </div>
      </dialog>
    </>
  );
}
