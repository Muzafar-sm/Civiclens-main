'use client';

import { FormEvent, Suspense, useEffect, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Navbar from '../../../components/Navbar';
import Button from '../../../components/Button';
import { useAuth } from '@/components/AuthProvider';
import { safeNextPath } from '@/lib/auth';
import { ApiError } from '@/types/documents';

const inputClass =
  'mt-1 block w-full rounded-md border border-gray-300 px-3 py-2 focus:outline-none focus:ring-2 focus:ring-primary-500';

function LoginForm() {
  const { status, signIn } = useAuth();
  const router = useRouter();
  const next = safeNextPath(useSearchParams().get('next'));
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (status === 'authenticated') router.replace(next);
  }, [next, router, status]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setSubmitting(true);
    setError(null);
    try {
      await signIn(String(form.get('email')), String(form.get('password')));
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : 'The CivicLens server cannot be reached. Try again shortly.'
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form onSubmit={(event) => void handleSubmit(event)} method="post" className="space-y-5">
      {error && (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {error}
        </p>
      )}
      <label className="block text-sm font-medium text-gray-700">
        Email
        <input name="email" type="email" autoComplete="username" required maxLength={320} className={inputClass} />
      </label>
      <label className="block text-sm font-medium text-gray-700">
        Password
        <input name="password" type="password" autoComplete="current-password" required maxLength={1024} className={inputClass} />
      </label>
      <Button type="submit" fullWidth disabled={submitting}>
        {submitting ? 'Signing in…' : 'Sign in'}
      </Button>
    </form>
  );
}

export default function LoginPage() {
  return (
    <>
      <Navbar />
      <main className="mx-auto max-w-md px-4 py-16">
        <div className="rounded-lg bg-white p-8 shadow">
          <h1 className="mb-6 text-2xl font-bold text-gray-900">Sign in</h1>
          <Suspense fallback={null}>
            <LoginForm />
          </Suspense>
          <p className="mt-6 text-sm text-gray-600">
            Accounts are created by your administrator, who can also reset your password.
          </p>
        </div>
      </main>
    </>
  );
}
