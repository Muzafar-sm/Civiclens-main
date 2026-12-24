'use client';

import React, { FormEvent, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import Navbar from '../../../components/Navbar';
import Footer from '../../../components/Footer';
import Button from '../../../components/Button';
import {
  askQuestion,
  deleteQuestion,
  formatTimestamp,
  getQuestion,
  listQuestions,
} from '@/lib/api';
import { ApiError } from '@/types/documents';
import type { Question } from '@/types/questions';

const POLL_MS = 2000;
const MIN_LENGTH = 3;
const MAX_LENGTH = 500;

const linkClass =
  'text-blue-600 hover:underline rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500';

const isActive = (question: Question) =>
  question.status === 'queued' || question.status === 'processing';

const errorText = (err: unknown) =>
  err instanceof ApiError
    ? err.message
    : 'The CivicLens server cannot be reached. Try again shortly.';

function Answer({ question }: { question: Question }) {
  const statements = question.answer?.statements ?? [];
  const dropped = question.answer?.dropped_statements ?? 0;
  return (
    <article className="rounded-lg bg-white p-6 shadow">
      <h2 className="break-words text-xl font-semibold text-gray-900">{question.text}</h2>
      <div role="status">
        {isActive(question) && (
          <p className="mt-4 text-gray-600">
            Looking for passages and checking the answer. You can leave this page.
          </p>
        )}
        {question.status === 'insufficient' && (
          <p className="mt-4 text-gray-800">
            Your documents do not contain enough information to answer this. Try the words
            the documents use, or{' '}
            <Link href={`/search?q=${encodeURIComponent(question.text)}`} className={linkClass}>
              search for matching passages
            </Link>
            .
          </p>
        )}
        {question.status === 'failed' && (
          <p className="mt-4 text-red-700">{question.error_message}</p>
        )}
      </div>
      {statements.length > 0 && (
        <ol className="mt-4 space-y-6">
          {statements.map((statement, index) => (
            <li key={index}>
              <p className="leading-relaxed text-gray-900">{statement.text}</p>
              <ul className="mt-2 space-y-2">
                {statement.citations.map((citation, position) => (
                  <li
                    key={position}
                    className="border-l-2 border-gray-300 pl-4 text-sm text-gray-600"
                  >
                    <blockquote className="whitespace-pre-line break-words">
                      “{citation.quote}”
                    </blockquote>
                    <Link
                      href={`/documents/${citation.document_id}?from=${citation.char_start}&to=${citation.char_end}`}
                      className={linkClass}
                    >
                      {citation.filename}
                      {citation.page !== null && `, page ${citation.page}`}
                    </Link>
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ol>
      )}
      {dropped > 0 && (
        <p className="mt-6 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          {dropped === 1 ? 'One statement was' : `${dropped} statements were`} removed because
          no quotation in your documents supported {dropped === 1 ? 'it' : 'them'}.
        </p>
      )}
      {question.status === 'answered' && (
        <p className="mt-6 text-sm text-gray-500">
          Written by AI ({question.model_name}). Each quotation was found in your documents,
          but it can still be misread. Open the source before relying on it.
        </p>
      )}
    </article>
  );
}

function AskQuestions() {
  const router = useRouter();
  const selectedId = Number(useSearchParams().get('id')) || null;
  const inputRef = useRef<HTMLInputElement>(null);
  const [recent, setRecent] = useState<Question[]>([]);
  const [selected, setSelected] = useState<Question | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [invalid, setInvalid] = useState(false);
  const [asking, setAsking] = useState(false);

  const loadRecent = useCallback(
    () => listQuestions().then(setRecent, (err: unknown) => setError(errorText(err))),
    []
  );
  useEffect(() => void loadRecent(), [loadRecent]);

  useEffect(() => {
    if (!selectedId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      let again = true;
      try {
        const question = await getQuestion(selectedId);
        if (stopped) return;
        setSelected(question);
        setError(null);
        again = isActive(question);
      } catch (err) {
        if (stopped) return;
        setError(errorText(err));
        // Deleted, or not this user's: asking again would not change that.
        again = !(err instanceof ApiError && err.status === 404);
      }
      if (again) timer = setTimeout(() => void poll(), POLL_MS);
    };
    void poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [selectedId]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const text = inputRef.current?.value.trim() ?? '';
    setInvalid(text.length < MIN_LENGTH);
    if (text.length < MIN_LENGTH) {
      inputRef.current?.focus();
      return;
    }
    // Each question can cost money, so a double click must not ask twice.
    if (asking) return;
    setAsking(true);
    setError(null);
    try {
      const question = await askQuestion(text);
      if (inputRef.current) inputRef.current.value = '';
      setSelected(question);
      setRecent((questions) => [question, ...questions]);
      router.push(`/ask?id=${question.id}`);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setAsking(false);
    }
  };

  const handleDelete = async (id: number) => {
    if (!window.confirm('Delete this question and its answer? This cannot be undone.')) return;
    try {
      await deleteQuestion(id);
      if (id === selectedId) router.push('/ask');
      await loadRecent();
    } catch (err) {
      setError(errorText(err));
    }
  };

  const shown = selected?.id === selectedId ? selected : null;
  return (
    <>
      <form onSubmit={(event) => void handleSubmit(event)} noValidate>
        <label htmlFor="question" className="block text-sm font-medium text-gray-700">
          Your question
        </label>
        <div className="mt-1 flex flex-col gap-3 sm:flex-row">
          <input
            ref={inputRef}
            id="question"
            type="text"
            maxLength={MAX_LENGTH}
            autoComplete="off"
            aria-invalid={invalid}
            aria-describedby={invalid ? 'question-error question-help' : 'question-help'}
            className="h-10 w-full min-w-0 rounded-md border border-gray-300 px-3 focus:outline-none focus:ring-2 focus:ring-primary-500 sm:w-auto sm:flex-1"
          />
          <Button type="submit" disabled={asking}>
            {asking ? 'Asking…' : 'Ask'}
          </Button>
        </div>
        {invalid && (
          <p id="question-error" role="alert" className="mt-2 text-sm text-red-700">
            Enter a question.
          </p>
        )}
        <p id="question-help" className="mt-2 text-sm text-gray-500">
          The answer uses only your own documents. The passages that match best, and your
          question, are sent to the AI provider (OpenAI).
        </p>
      </form>

      {error && (
        <p role="alert" className="mt-6 rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-800">
          {error}
        </p>
      )}

      <div className="mt-8">{shown && <Answer question={shown} />}</div>

      {recent.length > 0 && (
        <section className="mt-10" aria-labelledby="recent-heading">
          <h2 id="recent-heading" className="mb-3 text-lg font-semibold text-gray-900">
            Recent questions
          </h2>
          <ul className="divide-y divide-gray-200 rounded-lg bg-white shadow">
            {recent.map((question) => (
              <li key={question.id} className="flex items-center justify-between gap-4 p-4">
                <div className="min-w-0">
                  <Link href={`/ask?id=${question.id}`} className={`break-words ${linkClass}`}>
                    {question.text}
                  </Link>
                  <p className="text-xs text-gray-500">{formatTimestamp(question.created_at)}</p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleDelete(question.id)}
                  aria-label={`Delete question: ${question.text}`}
                  className="shrink-0 text-sm font-medium text-red-600 hover:text-red-800"
                >
                  Delete
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

export default function AskPage() {
  return (
    <>
      <Navbar />
      <main className="container mx-auto min-h-screen max-w-4xl px-4 py-12">
        <h1 className="mb-8 text-4xl font-bold text-primary-800">Ask your documents</h1>
        <Suspense fallback={null}>
          <AskQuestions />
        </Suspense>
      </main>
      <Footer />
    </>
  );
}
