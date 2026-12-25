import { useCallback, useRef, useState } from "react";
import { useApi } from "./shared";
import type { RecommendResult } from "./Recommend";

export function recommendationUrl(lang: string, enrich = true) {
  const params = new URLSearchParams();
  if (lang) params.set("language", lang);
  params.set("limit", "18");
  if (!enrich) params.set("enrich", "false");
  return "/api/recommendations?" + params;
}

export function useRecommendations(onExpired: () => void) {
  const [language, setLanguage] = useState("");
  const [removed, setRemoved] = useState<Set<number>>(() => new Set());
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const refreshed = useRef(false);
  const loadedLogin = useRef<string | null>(null);
  const rec = useApi<RecommendResult>(onExpired);

  const loadRecommendations = useCallback(
    (lang = language) => {
      refreshed.current = false;
      setNotice(null);
      void rec.load(recommendationUrl(lang));
    },
    [language, rec.load],
  );

  const ensureLoaded = useCallback(
    (login: string) => {
      if (!login || loadedLogin.current === login) return;
      loadedLogin.current = login;
      refreshed.current = false;
      setNotice(null);
      void rec.load(recommendationUrl(language));
    },
    [language, rec.load],
  );

  const clearRecommendations = useCallback(() => {
    loadedLogin.current = null;
    refreshed.current = false;
    rec.clear();
    setLanguage("");
    setRemoved(new Set());
    setProgress(null);
    setNotice(null);
  }, [rec.clear]);

  const markRemoved = useCallback((id: number) => {
    setRemoved((prev) => {
      const next = new Set(prev);
      next.add(id);
      return next;
    });
  }, []);

  const restoreRemoved = useCallback((id: number) => {
    setRemoved((prev) => {
      if (!prev.has(id)) return prev;
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
  }, []);

  return {
    rec,
    language,
    setLanguage,
    removed,
    markRemoved,
    restoreRemoved,
    loadRecommendations,
    ensureLoaded,
    clearRecommendations,
    notice,
    setNotice,
    progress,
    setProgress,
    refreshed,
  };
}

export type SharedRecommendations = ReturnType<typeof useRecommendations>;
