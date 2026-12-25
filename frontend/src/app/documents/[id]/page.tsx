'use client';

import React, { Suspense, useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import Navbar from '../../../../components/Navbar';
import Footer from '../../../../components/Footer';
import AskQuestions from '@/components/AskQuestions';
import DocumentAnalysisPanel from '@/components/DocumentAnalysisPanel';
import {
  deleteDocument,
  formatByteSize,
  formatTimestamp,
  getDocument,
  statusLabel,
} from '@/lib/api';
import { splitAtRange } from '@/lib/search';
import { ApiError, DocumentMetadata } from '@/types/documents';

function statusBadgeClass(status: string): string {
  switch (status) {
    case 'ready':
      return 'bg-green-100 text-green-800';
    case 'needs_ocr':
      return 'bg-amber-100 text-amber-900';
    case 'failed':
      return 'bg-red-100 text-red-800';
    default:
      return 'bg-gray-100 text-gray-800';
  }
}

function scrollToPassage(element: HTMLElement | null) {
  element?.scrollIntoView({ block: 'center' });
  element?.focus({ preventScroll: true });
}

function DocumentDetail() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const rawId = params?.id;
  const documentId =
    typeof rawId === 'string' ? Number.parseInt(rawId, 10) : Number.NaN;

  const [document, setDocument] = useState<DocumentMetadata | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [questionId, setQuestionId] = useState<number | null>(null);

  const loadDocument = useCallback(async () => {
    if (!Number.isInteger(documentId) || documentId <= 0) {
      setError('Invalid document ID.');
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const row = await getDocument(documentId, { includeText: true });
      setDocument(row);
    } catch (err) {
      setDocument(null);
      if (err instanceof ApiError && err.status === 404) {
        setError('Document not found.');
      } else {
        setError(
          err instanceof Error ? err.message : 'Failed to load document'
        );
      }
    } finally {
      setLoading(false);
    }
  }, [documentId]);

  useEffect(() => {
    void loadDocument();
  }, [loadDocument]);

  // Search results link to a character range of the extracted text.
  const from = searchParams.get('from');
  const to = searchParams.get('to');
  const passage = useMemo(
    () => splitAtRange(document?.raw_text ?? '', from, to),
    [document, from, to]
  );

  const hasText = Boolean(document?.raw_text?.trim());

  const handleDelete = async () => {
    if (!document) return;
    const confirmed = window.confirm(
      `Delete “${document.filename}” (ID ${document.id})? This cannot be undone.`
    );
    if (!confirmed) return;

    setActionError(null);
    setDeleting(true);
    try {
      await deleteDocument(document.id);
      router.push('/documents');
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          err.message ||
            `Document ${document.id} cannot be deleted because related insights exist.`
        );
      } else {
        setActionError(
          err instanceof Error ? err.message : 'Failed to delete document'
        );
      }
    } finally {
      setDeleting(false);
    }
  };

  return (
    <>
      <Navbar />
      <div className="min-h-screen bg-gray-50 py-12">
        <div className="container mx-auto px-4 sm:px-6 lg:px-8">
          <div className={`mx-auto ${hasText ? 'max-w-4xl lg:max-w-7xl' : 'max-w-4xl'}`}>
            <div className="mb-6">
              <Link
                href="/documents"
                className="text-sm text-blue-600 hover:underline"
              >
                ← Back to library
              </Link>
            </div>

            {loading && (
              <div className="bg-white rounded-lg shadow p-8 text-gray-600">
                Loading document…
              </div>
            )}

            {!loading && error && (
              <div className="bg-white rounded-lg shadow p-8" role="alert">
                <p className="text-red-700 mb-4">{error}</p>
                <button
                  type="button"
                  onClick={() => void loadDocument()}
                  className="rounded-md border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
                >
                  Retry
                </button>
              </div>
            )}

            {!loading && document && (
              <div
                className={
                  hasText
                    ? 'grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem] lg:items-start'
                    : undefined
                }
              >
                <div className="min-w-0 bg-white rounded-lg shadow p-6 space-y-6">
                  <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-4">
                    <div>
                      <h1 className="text-3xl font-bold text-gray-900 mb-2">
                        {document.filename}
                      </h1>
                      <span
                        className={`inline-flex px-2.5 py-1 rounded-full text-xs font-medium ${statusBadgeClass(document.status)}`}
                      >
                        {statusLabel(document.status)}
                      </span>
                      {hasText && (
                        <a
                          href="#ask-document"
                          className="ml-3 text-sm text-blue-600 hover:underline lg:hidden"
                        >
                          Ask about this document
                        </a>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleDelete()}
                      disabled={deleting}
                      className="rounded-md border border-red-300 px-4 py-2 text-sm font-medium text-red-700 hover:bg-red-50 disabled:opacity-50"
                    >
                      {deleting ? 'Deleting…' : 'Delete'}
                    </button>
                  </div>

                  {actionError && (
                    <div
                      className="p-3 rounded-md bg-amber-50 text-amber-900 text-sm border border-amber-200"
                      role="alert"
                    >
                      {actionError}
                    </div>
                  )}

                  <dl className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
                    <div>
                      <dt className="text-gray-500">Document ID</dt>
                      <dd className="font-medium text-gray-900">{document.id}</dd>
                    </div>
                    <div>
                      <dt className="text-gray-500">Content type</dt>
                      <dd className="font-medium text-gray-900">
                        {document.content_type ?? '—'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-gray-500">File size</dt>
                      <dd className="font-medium text-gray-900">
                        {formatByteSize(document.byte_size)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-gray-500">Word count</dt>
                      <dd className="font-medium text-gray-900">
                        {document.word_count ?? '—'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-gray-500">Page count</dt>
                      <dd className="font-medium text-gray-900">
                        {document.page_count ?? '—'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-gray-500">Ingested</dt>
                      <dd className="font-medium text-gray-900">
                        {formatTimestamp(document.ingested_at)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-gray-500">Updated</dt>
                      <dd className="font-medium text-gray-900">
                        {formatTimestamp(document.updated_at)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-gray-500">Processing status</dt>
                      <dd className="font-medium text-gray-900">
                        {statusLabel(document.status)}
                      </dd>
                    </div>
                  </dl>

                  {document.error_message && (
                    <div className="p-3 rounded-md bg-red-50 text-red-800 text-sm">
                      {document.error_message}
                    </div>
                  )}

                  <div>
                    <h2 className="text-lg font-semibold text-gray-900 mb-2">
                      Extracted text
                    </h2>
                    {document.raw_text ? (
                      <pre className="whitespace-pre-wrap break-words rounded-md bg-gray-50 border border-gray-200 p-4 text-sm text-gray-800 max-h-[32rem] overflow-auto">
                        {passage ? (
                          <>
                            {passage[0]}
                            <mark
                              key={`${from}-${to}`}
                              id="cited-passage"
                              // Runs when the passage appears, so it scrolls once.
                              ref={scrollToPassage}
                              tabIndex={-1}
                              className="bg-amber-100 text-gray-900 focus:outline-none"
                            >
                              {passage[1]}
                            </mark>
                            {passage[2]}
                          </>
                        ) : (
                          document.raw_text
                        )}
                      </pre>
                    ) : (
                      <p className="text-sm text-gray-600">
                        No extracted text is available for this document.
                      </p>
                    )}
                  </div>

                  <DocumentAnalysisPanel
                    documentId={document.id}
                    documentStatus={document.status}
                    hasExtractedText={hasText}
                  />
                </div>

                {hasText && (
                  <aside
                    id="ask-document"
                    aria-labelledby="ask-heading"
                    className="rounded-lg bg-white p-6 shadow lg:sticky lg:top-6 lg:max-h-[calc(100vh-3rem)] lg:overflow-y-auto"
                  >
                    <h2 id="ask-heading" className="mb-4 text-lg font-semibold text-gray-900">
                      Ask this document
                    </h2>
                    <AskQuestions
                      documentId={document.id}
                      selectedId={questionId}
                      onSelect={setQuestionId}
                    />
                  </aside>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
      <Footer />
    </>
  );
}

export default function DocumentDetailPage() {
  return (
    <Suspense fallback={null}>
      <DocumentDetail />
    </Suspense>
  );
}
