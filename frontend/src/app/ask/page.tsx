'use client';

import { Suspense } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Navbar from '../../../components/Navbar';
import Footer from '../../../components/Footer';
import AskQuestions from '@/components/AskQuestions';

function AskAllDocuments() {
  const router = useRouter();
  return (
    <AskQuestions
      selectedId={Number(useSearchParams().get('id')) || null}
      onSelect={(id) => router.push(id === null ? '/ask' : `/ask?id=${id}`)}
    />
  );
}

export default function AskPage() {
  return (
    <>
      <Navbar />
      <main className="container mx-auto min-h-screen max-w-4xl px-4 py-12">
        <h1 className="mb-8 text-4xl font-bold text-primary-800">Ask your documents</h1>
        <Suspense fallback={null}>
          <AskAllDocuments />
        </Suspense>
      </main>
      <Footer />
    </>
  );
}
