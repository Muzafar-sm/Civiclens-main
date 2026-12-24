'use client';

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import { usePathname, useRouter } from 'next/navigation';
import {
  SessionUser,
  fetchSession,
  login,
  logout,
  onSessionChange,
} from '@/lib/api';
import { isProtectedPath, loginPath } from '@/lib/auth';
import { ApiError } from '@/types/documents';

type AuthStatus = 'loading' | 'authenticated' | 'anonymous' | 'unreachable';

interface AuthContextValue {
  status: AuthStatus;
  user: SessionUser | null;
  signIn: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error('useAuth must be used inside AuthProvider');
  return value;
}

export default function AuthProvider({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [status, setStatus] = useState<AuthStatus>('loading');
  const [user, setUser] = useState<SessionUser | null>(null);

  const applyUser = useCallback((next: SessionUser | null) => {
    setUser(next);
    setStatus(next ? 'authenticated' : 'anonymous');
  }, []);

  const restore = useCallback(async () => {
    setStatus('loading');
    try {
      applyUser(await fetchSession());
    } catch (err) {
      setUser(null);
      // Only a definite 401 means signed out. An outage must not look like it.
      setStatus(
        err instanceof ApiError && err.status === 401 ? 'anonymous' : 'unreachable'
      );
    }
  }, [applyUser]);

  useEffect(() => {
    const unsubscribe = onSessionChange(applyUser);
    void restore();
    return unsubscribe;
  }, [applyUser, restore]);

  const isProtected = isProtectedPath(pathname);
  useEffect(() => {
    if (isProtected && status === 'anonymous') {
      router.replace(loginPath(pathname + window.location.search));
    }
  }, [isProtected, pathname, router, status]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      signIn: async (email, password) => applyUser(await login(email, password)),
      signOut: async () => {
        await logout();
        applyUser(null);
      },
    }),
    [applyUser, status, user]
  );

  let content = children;
  if (isProtected && status !== 'authenticated') {
    content =
      status === 'unreachable' ? (
        <main className="p-12 text-center" role="alert">
          <p className="mb-4 text-red-700">The CivicLens server cannot be reached.</p>
          <button
            type="button"
            onClick={() => void restore()}
            className="rounded-md border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
          >
            Retry
          </button>
        </main>
      ) : (
        <main className="p-12 text-center text-gray-600" role="status">
          Checking your session…
        </main>
      );
  }

  return (
    <AuthContext.Provider value={value}>
      {/* The key drops one user's page state if another signs in elsewhere. */}
      <React.Fragment key={isProtected ? user?.id : 'public'}>{content}</React.Fragment>
    </AuthContext.Provider>
  );
}
