'use client';

import { useState } from 'react';
import Link from 'next/link';
import DocumentUpload from '@/components/DocumentUpload';
import Navbar from '../../../components/Navbar';
import Footer from '../../../components/Footer';
import {
  formatByteSize,
  formatTimestamp,
  statusLabel,
  uploadDocument,
} from '@/lib/api';
import {
  ApiError,
  DocumentMetadata,
  DuplicateDocumentError,
} from '@/types/documents';

function statusStyles(status: string): string {
  switch (status) {
    case 'ready':
      return 'bg-green-50 text-green-800 border-green-200';
    case 'needs_ocr':
      return 'bg-amber-50 text-amber-900 border-amber-200';
    case 'failed':
      return 'bg-red-50 text-red-800 border-red-200';
    case 'processing':
    case 'uploaded':
      return 'bg-blue-50 text-blue-800 border-blue-200';
    default:
      return 'bg-gray-50 text-gray-800 border-gray-200';
  }
}

function statusExplanation(status: string): string {
  switch (status) {
    case 'ready':
      return 'Text was extracted successfully. AI analysis is not run during upload — open the document details page to analyse explicitly.';
    case 'needs_ocr':
      return 'The file was saved, but no extractable text was found. OCR is not available in this release.';
    case 'failed':
      return 'The file was saved, but text extraction failed.';
    default:
      return 'Upload completed. Check the status for processing details.';
  }
}

export default function AnalyzePage() {
  const [document, setDocument] = useState<DocumentMetadata | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [duplicateId, setDuplicateId] = useState<number | null>(null);

  const handleUpload = async (file: File) => {
    setError(null);
    setDuplicateId(null);
    try {
      const uploaded = await uploadDocument(file);
      setDocument(uploaded);
    } catch (err) {
      setDocument(null);
      if (err instanceof DuplicateDocumentError) {
        setDuplicateId(err.existingId);
        setError(
          `${err.message} Existing document ID: ${err.existingId}.`
        );
        return;
      }
      if (err instanceof ApiError) {
        if (err.status === 413) {
          setError('File exceeds the 10 MB upload limit.');
          return;
        }
        if (err.status === 400) {
          setError(err.message);
          return;
        }
        setError(err.message || 'Failed to upload document. Please try again.');
        return;
      }
      setError(
        err instanceof Error
          ? err.message
          : 'Failed to upload document. Please try again.'
      );
    }
  };

  return (
    <>
      <Navbar />
      <div className="min-h-screen bg-gradient-to-br from-blue-50 to-indigo-100">
        <main className="container mx-auto px-4 py-8">
          {!document ? (
            <section className="max-w-4xl mx-auto">
              <div className="text-center mb-8">
                <h2 className="text-3xl font-bold text-gray-900 mb-4">
                  Upload a Document
                </h2>
                <p className="text-lg text-gray-600">
                  Store a PDF or text file and extract plain text. Upload does not
                  run AI analysis.
                </p>
              </div>

              {error && (
                <div
                  className="max-w-2xl mx-auto mb-8 p-4 bg-red-50 text-red-700 rounded-lg"
                  role="alert"
                >
                  <p>{error}</p>
                  {duplicateId !== null && (
                    <p className="mt-2">
                      <Link
                        href={`/documents/${duplicateId}`}
                        className="underline font-medium"
                      >
                        Open existing document #{duplicateId}
                      </Link>
                    </p>
                  )}
                </div>
              )}
              <DocumentUpload onUpload={handleUpload} />
            </section>
          ) : (
            <section className="max-w-3xl mx-auto">
              <div
                className={`rounded-lg border p-6 mb-6 ${statusStyles(document.status)}`}
              >
                <p className="text-sm font-medium uppercase tracking-wide mb-1">
                  {statusLabel(document.status)}
                </p>
                <p>{statusExplanation(document.status)}</p>
              </div>

              <div className="bg-white rounded-lg shadow-sm p-6 space-y-4">
                <h2 className="text-2xl font-semibold text-gray-900">
                  {document.filename}
                </h2>
                <dl className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
                  <div>
                    <dt className="text-gray-500">Document ID</dt>
                    <dd className="font-medium text-gray-900">{document.id}</dd>
                  </div>
                  <div>
                    <dt className="text-gray-500">Status</dt>
                    <dd className="font-medium text-gray-900">
                      {statusLabel(document.status)}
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
                    <dt className="text-gray-500">Size</dt>
                    <dd className="font-medium text-gray-900">
                      {formatByteSize(document.byte_size)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-gray-500">Ingested</dt>
                    <dd className="font-medium text-gray-900">
                      {formatTimestamp(document.ingested_at)}
                    </dd>
                  </div>
                </dl>

                {document.error_message && (
                  <div className="p-3 rounded-md bg-red-50 text-red-800 text-sm">
                    {document.error_message}
                  </div>
                )}

                <div className="flex flex-wrap gap-3 pt-2">
                  <Link
                    href={`/documents/${document.id}`}
                    className="inline-flex items-center rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
                  >
                    {document.status === 'ready'
                      ? 'Open document to analyse'
                      : 'View document details'}
                  </Link>
                  <Link
                    href="/documents"
                    className="inline-flex items-center rounded-md border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
                  >
                    Document library
                  </Link>
                  <button
                    type="button"
                    onClick={() => {
                      setDocument(null);
                      setError(null);
                      setDuplicateId(null);
                    }}
                    className="inline-flex items-center rounded-md border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
                  >
                    Upload another
                  </button>
                </div>
              </div>
            </section>
          )}
        </main>
      </div>
      <Footer />
    </>
  );
}
