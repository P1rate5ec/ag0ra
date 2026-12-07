"use client";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { clearSession, getSession, setSession, devSession, type Session } from "./session";
import { config } from "@/lib/config";
import { logoutUrl } from "./oidc";

interface AuthState {
  session: Session | null;
  ready: boolean;
  signInDev: (userId: string) => void;
  signOut: () => void;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setS] = useState<Session | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let s = getSession();
    // Mock mode without dev auth still needs a session so screens render: sign in as the fixture user.
    if (!s && config.mock && !config.devAuth) {
      s = devSession("u_ada:moderator");
      setSession(s);
    }
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reading browser storage once on mount
    setS(s);
    setReady(true);
  }, []);

  const signInDev = useCallback((userId: string) => {
    const s = devSession(userId);
    setSession(s);
    setS(s);
  }, []);

  const signOut = useCallback(() => {
    const idToken = session?.idToken;
    const wasOidc = session?.kind === "oidc";
    clearSession();
    setS(null);
    if (wasOidc) window.location.assign(logoutUrl(idToken));
  }, [session]);

  const value = useMemo(() => ({ session, ready, signInDev, signOut }), [session, ready, signInDev, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
