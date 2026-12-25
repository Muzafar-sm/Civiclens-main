'use client';

import React, { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import Button from '../../components/Button';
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

function Answer({ question, inDocument }: { question: Question; inDocument: boolean }) {
  const Heading = inDocument ? 'h3' : 'h2';
  const statements = question.answer?.statements ?? [];
  const dropped = question.answer?.dropped_statements ?? 0;
  return (
    <article className={inDocument ? '' : 'rounded-lg bg-white p-6 shadow'}>
      <Heading
        className={`break-words font-semibold text-gray-900 ${inDocument ? '' : 'text-xl'}`}
      >
        {question.text}
      </Heading>
      <div role="status">
        {isActive(question) && (
          <p className="mt-4 text-gray-600">
            Looking for passages and checking the answer. You can leave this page.
          </p>
        )}
        {question.status === 'insufficient' && (
          <p className="mt-4 text-gray-800">
            {inDocument ? 'This document does' : 'Your documents do'} not contain enough
            information to answer this. Try the words the documents use, or{' '}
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
                      // The document page scrolls to a new passage itself; this
                      // returns to one that is already marked.
                      scroll={!inDocument}
                      onClick={() =>
                        document
                          .getElementById('cited-passage')
                          ?.scrollIntoView({ block: 'center' })
                      }
                    >
                      {inDocument ? 'Show in text' : citation.filename}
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

interface AskQuestionsProps {
  /** Ask about this document only. Without it: about all of the user's documents. */
  documentId?: number;
  selectedId: number | null;
  onSelect: (id: number | null) => void;
}

export default function AskQuestions({ documentId, selectedId, onSelect }: AskQuestionsProps) {
  const inDocument = documentId !== undefined;
  const inputRef = useRef<HTMLInputElement>(null);
  const [recent, setRecent] = useState<Question[]>([]);
  const [selected, setSelected] = useState<Question | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [invalid, setInvalid] = useState(false);
  const [asking, setAsking] = useState(false);

  const loadRecent = useCallback(
    () =>
      listQuestions(documentId).then(setRecent, (err: unknown) => setError(errorText(err))),
    [documentId]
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
      const question = await askQuestion(text, documentId);
      if (inputRef.current) inputRef.current.value = '';
      setSelected(question);
      setRecent((questions) => [question, ...questions]);
      onSelect(question.id);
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
      if (id === selectedId) onSelect(null);
      await loadRecent();
    } catch (err) {
      setError(errorText(err));
    }
  };

  const RecentHeading = inDocument ? 'h3' : 'h2';
  const shown = selected?.id === selectedId ? selected : null;
  return (
    <>
      <form onSubmit={(event) => void handleSubmit(event)} noValidate>
        <label htmlFor="question" className="block text-sm font-medium text-gray-700">
          Your question
        </label>
        <div className={`mt-1 flex flex-col gap-3 ${inDocument ? '' : 'sm:flex-row'}`}>
          <input
            ref={inputRef}
            id="question"
            type="text"
            maxLength={MAX_LENGTH}
            autoComplete="off"
            aria-invalid={invalid}
            aria-describedby={invalid ? 'question-error question-help' : 'question-help'}
            className={`h-10 w-full min-w-0 shrink-0 rounded-md border border-gray-300 px-3 focus:outline-none focus:ring-2 focus:ring-primary-500 ${
              inDocument ? '' : 'sm:w-auto sm:flex-1'
            }`}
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
          The answer uses only {inDocument ? 'this document' : 'your own documents'}. The
          passages that match best, and your question, are sent to the AI provider.
        </p>
      </form>

      {error && (
        <p
          role="alert"
          className="mt-6 rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-800"
        >
          {error}
        </p>
      )}

      <div className={inDocument ? 'mt-6' : 'mt-8'}>
        {shown && <Answer question={shown} inDocument={inDocument} />}
      </div>

      {recent.length > 0 && (
        <section
          className={inDocument ? 'mt-6 border-t border-gray-200 pt-6' : 'mt-10'}
          aria-labelledby="recent-heading"
        >
          <RecentHeading
            id="recent-heading"
            className={`mb-3 font-semibold text-gray-900 ${inDocument ? '' : 'text-lg'}`}
          >
            Recent questions
          </RecentHeading>
          <ul
            className={`divide-y divide-gray-200 ${
              inDocument ? '' : 'rounded-lg bg-white px-4 shadow'
            }`}
          >
            {recent.map((question) => (
              <li key={question.id} className="flex items-center justify-between gap-4 py-4">
                <div className="min-w-0">
                  <button
                    type="button"
                    onClick={() => onSelect(question.id)}
                    aria-current={question.id === selectedId || undefined}
                    className={`break-words text-left ${linkClass}`}
                  >
                    {question.text}
                  </button>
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
