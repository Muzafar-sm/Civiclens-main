'use client';

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import Navbar from '../../../components/Navbar';
import Footer from '../../../components/Footer';
import { formatTimestamp, listDocuments, statusLabel } from '@/lib/api';
import type { DocumentMetadata } from '@/types/documents';

export default function DashboardPage() {
  const [documents, setDocuments] = useState<DocumentMetadata[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listDocuments()
      .then(setDocuments)
      .catch((err: unknown) =>
        setError(err instanceof Error ? err.message : 'Failed to load documents')
      );
  }, []);

  const count = (...statuses: string[]) =>
    documents?.filter((doc) => statuses.includes(doc.status)).length ?? 0;

  return (
    <>
      <Navbar />
      <main className="container mx-auto min-h-screen max-w-5xl px-4 py-12">
        <h1 className="mb-8 text-4xl font-bold text-primary-800">Dashboard</h1>
        {error && <p role="alert" className="text-red-700">{error}</p>}
        {!error && !documents && <p className="text-gray-600">Loading…</p>}
        {documents && (
          <>
            <dl className="mb-10 grid grid-cols-1 gap-6 sm:grid-cols-3">
              {[
                ['Your documents', documents.length],
                ['Ready to analyse', count('ready')],
                ['Need attention', count('failed', 'needs_ocr')],
              ].map(([label, value]) => (
                <div key={label} className="rounded-lg bg-white p-6 shadow">
                  <dt className="text-sm text-gray-500">{label}</dt>
                  <dd className="mt-1 text-3xl font-semibold text-gray-900">{value}</dd>
                </div>
              ))}
            </dl>
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-xl font-semibold text-gray-900">Recent documents</h2>
              <Link href="/documents" className="text-sm font-medium text-blue-600 hover:underline">
                View all
              </Link>
            </div>
            {documents.length === 0 ? (
              <p className="rounded-lg bg-white p-8 text-center text-gray-600 shadow">
                No documents yet.{' '}
                <Link href="/analyze" className="text-blue-600 hover:underline">
                  Upload your first document
                </Link>
              </p>
            ) : (
              <ul className="divide-y divide-gray-200 rounded-lg bg-white shadow">
                {documents.slice(0, 5).map((doc) => (
                  <li key={doc.id} className="flex justify-between gap-4 p-4">
                    <Link
                      href={`/documents/${doc.id}`}
                      className="truncate font-medium text-gray-900 hover:text-blue-700"
                    >
                      {doc.filename}
                    </Link>
                    <span className="shrink-0 text-sm text-gray-500">
                      {statusLabel(doc.status)} · {formatTimestamp(doc.ingested_at)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </main>
      <Footer />
    </>
  );
}
