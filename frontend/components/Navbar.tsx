'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useAuth } from '@/components/AuthProvider';

const linkClass = 'text-gray-200 hover:text-white px-3 py-2 font-medium';

export default function Navbar() {
  const { status, user, signOut } = useAuth();
  const [signingOut, setSigningOut] = useState(false);
  const [signOutError, setSignOutError] = useState<string | null>(null);

  const handleSignOut = async () => {
    setSigningOut(true);
    setSignOutError(null);
    try {
      await signOut();
    } catch {
      // The server session is still valid, so do not pretend it ended.
      setSignOutError('Could not sign out. Check your connection and try again.');
    } finally {
      setSigningOut(false);
    }
  };

  return (
<nav className="bg-black text-white p-4 shadow-md">
  <div className="container mx-auto flex justify-between items-center">
    <div className="flex items-center">
      <svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M8 3H7a2 2 0 0 0-2 2v5a2 2 0 0 0 2 2h1"></path>
        <path d="M16 3h1a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-1"></path>
        <path d="M12 8v8"></path>
        <path d="m9 11 3 3 3-3"></path>
        <path d="M19 21H5a2 2 0 0 1-2-2v-6"></path>
        <path d="M21 12v7a2 2 0 0 1-2 2"></path>
      </svg>
      <Link href="/">
        <h1 className="text-3xl font-bold cursor-pointer ml-2">CivicLens</h1>
      </Link>
    </div>
    <div className="flex flex-wrap items-center gap-x-4">
      {status === 'authenticated' ? (
        <>
          <Link href="/dashboard" className={linkClass}>Dashboard</Link>
          <Link href="/documents" className={linkClass}>Documents</Link>
          <Link href="/search" className={linkClass}>Search</Link>
          <Link href="/ask" className={linkClass}>Ask</Link>
          <Link href="/analyze" className={linkClass}>Upload</Link>
          <span className="hidden md:inline text-sm text-gray-400 max-w-[14rem] truncate">{user?.email}</span>
          <button type="button" onClick={() => void handleSignOut()} disabled={signingOut} className={linkClass}>
            {signingOut ? 'Signing out…' : 'Sign out'}
          </button>
        </>
      ) : (
        <Link href="/login" className={linkClass}>Sign in</Link>
      )}
    </div>
  </div>
  {signOutError && (
    <p role="alert" className="container mx-auto pt-2 text-sm text-red-300">{signOutError}</p>
  )}
</nav>

  );
}