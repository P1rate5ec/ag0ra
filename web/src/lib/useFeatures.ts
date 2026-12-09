"use client";
import { useSyncExternalStore } from "react";
import { getServerSessionState, getSessionState, subscribeSession } from "@/lib/auth/session";
import { featuresApi, type FeatureSet } from "@/lib/api/features";
import { useApi, type ApiState } from "@/lib/useApi";

/** GET /v1/features for the signed-in member (refetched when the member changes). Works outside AuthProvider too
 * (screens rendered on their own in tests): it reads the stored session.
 *
 * Review R3: keyed on the member of the session state, which keeps the user id of a session that ended, so a
 * session expiry does not refetch (a refetch would answer 401 and switch every module off, unmounting module pages,
 * and any unsaved input, under the "session ended" prompt). If a later fetch for the same member fails (401 while
 * expired, a network error), the last feature set that member had is kept. */
/** The last feature set fetched, by member (one entry: another member never gets it). Written by the fetcher, not
 * during render. */
const lastByMember = new Map<string, FeatureSet>();

async function fetchFor(userId: string | undefined): Promise<FeatureSet> {
  const data = await featuresApi.get();
  lastByMember.clear();
  if (userId) lastByMember.set(userId, data);
  return data;
}

export function useFeatures(): ApiState<FeatureSet> {
  const { session, expired } = useSyncExternalStore(subscribeSession, getSessionState, getServerSessionState);
  const userId = session?.userId;
  const live = useApi(() => fetchFor(userId), [userId]);
  const kept = userId ? lastByMember.get(userId) : undefined;
  if (kept && (expired || live.error) && (live.error || !live.data)) {
    return { ...live, data: kept, error: null, loading: false, isPending: false };
  }
  return live;
}
