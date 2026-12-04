import React, { createContext, useContext, useEffect, useMemo, useState } from 'react';
import Keycloak from 'keycloak-js';
import type { AuthProfile } from './types';

declare global {
  interface Window {
    dispatchHubConfig?: {
      oidcUrl: string;
      oidcRealm: string;
      oidcClientId: string;
    };
  }
}

const config = window.dispatchHubConfig;
const keycloak = new Keycloak({
  url: config?.oidcUrl ?? 'http://localhost:8081',
  realm: config?.oidcRealm ?? 'dispatchhub',
  clientId: config?.oidcClientId ?? 'dispatchhub-web',
});

interface AuthContextValue {
  profile: AuthProfile | null;
  loading: boolean;
  error: string;
  signIn: () => void;
  signOut: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function messageFrom(error: unknown): string {
  return error instanceof Error ? error.message : 'Sign-in could not be completed.';
}

export function getAccessToken(): string | undefined {
  return keycloak.token;
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [profile, setProfile] = useState<AuthProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    const authenticate = async () => {
      try {
        const signedIn = await keycloak.init({
          onLoad: 'login-required',
          pkceMethod: 'S256',
          checkLoginIframe: false,
        });
        if (!signedIn) return;
        await keycloak.updateToken(30);
        const response = await fetch('/api/auth/me', {
          headers: { Authorization: `Bearer ${keycloak.token}` },
        });
        const body: unknown = await response.json().catch(() => ({}));
        if (!response.ok) {
          const detail = typeof body === 'object' && body !== null && 'detail' in body ? body.detail : undefined;
          throw new Error(typeof detail === 'string' ? detail : 'Could not load your DispatchHub profile.');
        }
        if (active) setProfile(body as AuthProfile);
      } catch (failure) {
        if (active) setError(messageFrom(failure));
      } finally {
        if (active) setLoading(false);
      }
    };
    void authenticate();
    const refresh = window.setInterval(() => {
      if (keycloak.authenticated) {
        void keycloak.updateToken(45).catch(() => keycloak.login());
      }
    }, 30_000);
    keycloak.onTokenExpired = () => {
      void keycloak.updateToken(30).catch(() => keycloak.login());
    };
    return () => {
      active = false;
      window.clearInterval(refresh);
      keycloak.onTokenExpired = undefined;
    };
  }, []);

  const value = useMemo<AuthContextValue>(() => ({
    profile,
    loading,
    error,
    signIn: () => { void keycloak.login(); },
    signOut: () => { void keycloak.logout({ redirectUri: window.location.origin }); },
  }), [profile, loading, error]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const auth = useContext(AuthContext);
  if (!auth) throw new Error('useAuth must be used inside AuthProvider.');
  return auth;
}
