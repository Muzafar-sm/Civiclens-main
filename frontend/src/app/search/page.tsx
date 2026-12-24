'use client';

import React, { FormEvent, Suspense, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { FileText } from 'lucide-react';
import Navbar from '../../../components/Navbar';
import Footer from '../../../components/Footer';
import Button from '../../../components/Button';
import { searchDocuments } from '@/lib/api';
import { markQueryWords } from '@/lib/search';
import { ApiError } from '@/types/documents';
import type { SearchPassage, SearchResponse } from '@/types/search';

const MAX_QUERY_LENGTH = 500;
const MAX_PASSAGES = 10;

const linkClass =
  'text-blue-600 hover:underline rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-500';

function PassageCard({ passage, query }: { passage: SearchPassage; query: string }) {
  const location = [
    passage.page !== null ? `Page ${passage.page}` : null,
    // The match itself may be under a later heading in the same passage.
    passage.heading && `Begins under “${passage.heading}”`,
  ].filter(Boolean);
  const href = `/documents/${passage.document_id}?from=${passage.char_start}&to=${passage.char_end}`;
  return (
    <li className="rounded-lg bg-white p-6 shadow">
      <h2 className="flex items-start gap-2 text-lg font-semibold text-gray-900">
        <FileText className="mt-1 h-5 w-5 shrink-0 text-gray-400" aria-hidden="true" />
        <span className="min-w-0 break-words">{passage.filename}</span>
      </h2>
      {location.length > 0 && (
        <p className="mt-1 text-sm text-gray-500">{location.join(' · ')}</p>
      )}
      <blockquote className="mt-4 whitespace-pre-line break-words border-l-2 border-gray-300 pl-4 leading-relaxed text-gray-800">
        {markQueryWords(passage.text.trim(), query).map((part, index) =>
          part.marked ? (
            <mark key={index} className="rounded-sm bg-amber-100 text-gray-900">
              {part.text}
            </mark>
          ) : (
            <React.Fragment key={index}>{part.text}</React.Fragment>
          )
        )}
      </blockquote>
      <p className="mt-4 text-sm font-medium">
        <Link href={href} className={linkClass}>
          Open in document<span className="sr-only">: {passage.filename}</span>
        </Link>
      </p>
    </li>
  );
}

type Outcome = { key: string; response?: SearchResponse; error?: string };

function DocumentSearch() {
  const router = useRouter();
  const query = (useSearchParams().get('q') ?? '').trim();
  const inputRef = useRef<HTMLInputElement>(null);
  const [invalid, setInvalid] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  // The URL decides what is searched, so submitting the same words again,
  // or typing, sends nothing.
  const key = `${attempt}:${query}`;
  useEffect(() => {
    if (!query) return;
    let current = true;
    searchDocuments(query, MAX_PASSAGES).then(
      (response) => current && setOutcome({ key, response }),
      (err: unknown) =>
        current &&
        setOutcome({
          key,
          error:
            err instanceof ApiError
              ? err.message
              : 'The CivicLens server cannot be reached. Try again shortly.',
        })
    );
    return () => {
      current = false;
    };
  }, [key, query]);

  // Follow the URL when Back, Forward or a bookmark changes it.
  useEffect(() => {
    if (inputRef.current) inputRef.current.value = query;
  }, [query]);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const next = inputRef.current?.value.trim() ?? '';
    setInvalid(!next);
    if (!next) {
      inputRef.current?.focus();
    } else if (next !== query) {
      router.push(`/search?q=${encodeURIComponent(next)}`);
    }
  };

  const handleClear = () => {
    if (inputRef.current) inputRef.current.value = '';
    setInvalid(false);
    if (query) router.push('/search');
    inputRef.current?.focus();
  };

  const { response, error } = outcome?.key === key ? outcome : {};
  const loading = Boolean(query) && !response && !error;
  const count = response?.passages.length ?? 0;

  return (
    <>
      <form role="search" onSubmit={handleSubmit} noValidate>
        <label htmlFor="search-query" className="block text-sm font-medium text-gray-700">
          Words, a phrase, a date or an amount
        </label>
        <div className="mt-1 flex flex-col gap-3 sm:flex-row">
          <input
            ref={inputRef}
            id="search-query"
            type="text"
            defaultValue={query}
            maxLength={MAX_QUERY_LENGTH}
            autoComplete="off"
            enterKeyHint="search"
            aria-invalid={invalid}
            aria-describedby={invalid ? 'search-error' : undefined}
            className="h-10 w-full min-w-0 rounded-md sm:w-auto sm:flex-1 border border-gray-300 px-3 focus:outline-none focus:ring-2 focus:ring-primary-500"
          />
          <Button type="submit">Search</Button>
          <Button variant="outline" onClick={handleClear}>
            Clear
          </Button>
        </div>
        {invalid && (
          <p id="search-error" role="alert" className="mt-2 text-sm text-red-700">
            Enter at least one word to search for.
          </p>
        )}
      </form>

      <p role="status" className="mt-8 text-sm text-gray-600">
        {loading && 'Searching your documents…'}
        {count > 0 &&
          (count === MAX_PASSAGES
            ? `The ${count} best passages. Add a word to narrow the search.`
            : `${count} ${count === 1 ? 'passage' : 'passages'} found.`)}
      </p>

      {!query && (
        <div className="rounded-lg bg-white p-8 text-gray-700 shadow">
          <p>
            Search the text of the documents you have uploaded. Results are passages quoted
            from them, with a link to the place in the document.
          </p>
          <ul className="mt-4 list-disc space-y-1 pl-5 text-sm text-gray-600">
            <li>All words must appear in the same passage.</li>
            <li>Use quotation marks for an exact phrase: “monthly progress reports”.</li>
            <li>Put a minus sign before a word to leave it out: pipe -water.</li>
          </ul>
        </div>
      )}

      {error && (
        <div role="alert" className="rounded-lg bg-white p-8 text-center shadow">
          <p className="mb-4 text-red-700">{error}</p>
          <Button variant="outline" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </Button>
        </div>
      )}

      {response && response.notices.length > 0 && (
        <ul className="mb-4 space-y-1 rounded-md border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          {response.notices.map((notice) => (
            <li key={notice}>{notice}</li>
          ))}
        </ul>
      )}

      {response && count === 0 && (
        <p className="rounded-lg bg-white p-8 text-center text-gray-600 shadow">
          Nothing to show for “{query}”. Try fewer or different words, or check the{' '}
          <Link href="/documents" className={linkClass}>
            document library
          </Link>
          .
        </p>
      )}

      {count > 0 && (
        <>
          <ol className="mt-4 space-y-6">
            {response?.passages.map((passage) => (
              <PassageCard key={passage.chunk_id} passage={passage} query={query} />
            ))}
          </ol>
          <p className="mt-4 text-sm text-gray-500">
            Highlights show your words exactly as typed. Other forms of a word can match
            without being highlighted.
          </p>
        </>
      )}
    </>
  );
}

export default function SearchPage() {
  return (
    <>
      <Navbar />
      <main className="container mx-auto min-h-screen max-w-4xl px-4 py-12">
        <h1 className="mb-8 text-4xl font-bold text-primary-800">Search documents</h1>
        <Suspense fallback={null}>
          <DocumentSearch />
        </Suspense>
      </main>
      <Footer />
    </>
  );
}
