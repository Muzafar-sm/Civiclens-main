'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { FileText, Trash2 } from 'lucide-react';
import Navbar from '../../../components/Navbar';
import Footer from '../../../components/Footer';
import {
  deleteDocument,
  formatByteSize,
  formatTimestamp,
  listDocuments,
  statusLabel,
} from '@/lib/api';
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

const DocumentLibraryPage: React.FC = () => {
  const [documents, setDocuments] = useState<DocumentMetadata[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);

  const loadDocuments = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const rows = await listDocuments();
      setDocuments(rows);
    } catch (err) {
      setDocuments([]);
      setError(
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : 'Failed to load documents'
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDocuments();
  }, [loadDocuments]);

  const handleDelete = async (doc: DocumentMetadata) => {
    const confirmed = window.confirm(
      `Delete “${doc.filename}” (ID ${doc.id})? This cannot be undone.`
    );
    if (!confirmed) return;

    setActionError(null);
    setDeletingId(doc.id);
    try {
      await deleteDocument(doc.id);
      setDocuments((current) => current.filter((item) => item.id !== doc.id));
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          err.message ||
            `Document ${doc.id} cannot be deleted because related insights exist.`
        );
      } else {
        setActionError(
          err instanceof Error ? err.message : 'Failed to delete document'
        );
      }
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <>
      <Navbar />
      <div className="min-h-screen bg-gray-50 py-12">
        <div className="container mx-auto px-4 sm:px-6 lg:px-8">
          <div className="max-w-5xl mx-auto">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-8">
              <h1 className="text-4xl font-bold text-primary-800">
                Document Library
              </h1>
              <Link
                href="/analyze"
                className="inline-flex items-center justify-center rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
              >
                Upload document
              </Link>
            </div>

            {actionError && (
              <div
                className="mb-6 p-4 bg-amber-50 text-amber-900 rounded-lg border border-amber-200"
                role="alert"
              >
                {actionError}
              </div>
            )}

            {loading && (
              <div className="bg-white rounded-lg shadow p-8 text-center text-gray-600">
                Loading documents…
              </div>
            )}

            {!loading && error && (
              <div
                className="bg-white rounded-lg shadow p-8 text-center"
                role="alert"
              >
                <p className="text-red-700 mb-4">{error}</p>
                <button
                  type="button"
                  onClick={() => void loadDocuments()}
                  className="rounded-md border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
                >
                  Retry
                </button>
              </div>
            )}

            {!loading && !error && documents.length === 0 && (
              <div className="bg-white rounded-lg shadow p-8 text-center text-gray-600">
                <FileText className="w-10 h-10 mx-auto mb-3 text-gray-400" />
                <p className="mb-2">No documents have been uploaded yet.</p>
                <Link href="/analyze" className="text-blue-600 hover:underline">
                  Upload your first document
                </Link>
              </div>
            )}

            {!loading && !error && documents.length > 0 && (
              <div className="bg-white rounded-lg shadow overflow-hidden">
                <ul className="divide-y divide-gray-200">
                  {documents.map((doc) => (
                    <li
                      key={doc.id}
                      className="p-5 flex flex-col md:flex-row md:items-center md:justify-between gap-4"
                    >
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2 mb-1">
                          <Link
                            href={`/documents/${doc.id}`}
                            className="text-lg font-semibold text-gray-900 hover:text-blue-700 truncate"
                          >
                            {doc.filename}
                          </Link>
                          <span
                            className={`px-2 py-0.5 rounded-full text-xs font-medium ${statusBadgeClass(doc.status)}`}
                          >
                            {statusLabel(doc.status)}
                          </span>
                        </div>
                        <p className="text-sm text-gray-500">
                          ID {doc.id} · {formatByteSize(doc.byte_size)} ·{' '}
                          {formatTimestamp(doc.ingested_at)}
                          {doc.word_count != null ? ` · ${doc.word_count} words` : ''}
                          {doc.page_count != null ? ` · ${doc.page_count} pages` : ''}
                        </p>
                        {doc.error_message && (
                          <p className="text-sm text-red-700 mt-1">
                            {doc.error_message}
                          </p>
                        )}
                      </div>
                      <div className="flex items-center gap-3 shrink-0">
                        <Link
                          href={`/documents/${doc.id}`}
                          className="text-sm font-medium text-blue-600 hover:text-blue-800"
                        >
                          View
                        </Link>
                        <button
                          type="button"
                          onClick={() => void handleDelete(doc)}
                          disabled={deletingId === doc.id}
                          className="inline-flex items-center gap-1 text-sm font-medium text-red-600 hover:text-red-800 disabled:opacity-50"
                        >
                          <Trash2 className="w-4 h-4" />
                          {deletingId === doc.id ? 'Deleting…' : 'Delete'}
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      </div>
      <Footer />
    </>
  );
};

export default DocumentLibraryPage;
