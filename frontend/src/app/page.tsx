"use client";
import React from 'react';
import Link from 'next/link';
import { CalendarDays, FileText, History, Quote } from 'lucide-react';
import Button from '../../components/Button';
import Navbar from '../../components/Navbar';
import Footer from '../../components/Footer';

const FEATURES = [
  {
    icon: FileText,
    title: 'Summary and key findings',
    description: 'An executive summary, key findings, named entities and topics for each document.',
  },
  {
    icon: Quote,
    title: 'Evidence for each finding',
    description: 'Findings are kept only when their supporting quote is found in the document text.',
  },
  {
    icon: CalendarDays,
    title: 'Dates and figures',
    description: 'Important dates and numbers, shown with their context and source quote.',
  },
  {
    icon: History,
    title: 'Analysis history',
    description: 'Every analysis is kept with its model, prompt version and time.',
  },
];

export default function HomePage() {
  return (
    <>
    <Navbar />
    <div className="min-h-screen">
      {/* Hero Section */}
      <section className="bg-black from-primary-800 to-primary-900 text-white py-20">
        <div className="container mx-auto px-4 sm:px-6 lg:px-8">
          <div className="max-w-3xl mx-auto text-center">
            <h1 className="text-4xl sm:text-5xl font-bold mb-6 leading-tight">
              AI-Powered Analysis for Civic Policies
            </h1>
            <p className="text-xl mb-8 text-gray-100">
              Upload a policy, report or notification as a PDF or text file and get a summary, key findings and quotes from the source text that support them.
            </p>
            <div className="flex flex-col sm:flex-row justify-center space-y-4 sm:space-y-0 sm:space-x-4">
              <Link href="/analyze">
                <Button size="lg" className="w-full sm:w-auto">
                  Analyze a Document
                </Button>
              </Link>
            </div>
          </div>
        </div>
      </section>

      {/* Features Section */}
      <section className="py-16 bg-gray-50">
        <div className="container mx-auto px-4 sm:px-6 lg:px-8">
          <div className="text-center mb-16">
            <h2 className="text-3xl font-bold text-gray-900 mb-4">What CivicLens does</h2>
            <p className="text-lg text-gray-600 max-w-3xl mx-auto">
              AI output can be wrong. Check important findings against the original document.
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-8">
            {FEATURES.map(({ icon: Icon, title, description }) => (
              <div key={title} className="bg-white rounded-lg shadow-sm p-8">
                <div className="h-12 w-12 bg-primary-100 rounded-lg text-primary-700 flex items-center justify-center mb-6">
                  <Icon className="h-6 w-6" aria-hidden="true" />
                </div>
                <h3 className="text-xl font-semibold text-gray-900 mb-2">{title}</h3>
                <p className="text-gray-600">{description}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* CTA Section */}
      <section className="py-16 bg-black from-secondary-600 to-secondary-700 text-white">
        <div className="container mx-auto px-4 sm:px-6 lg:px-8 text-center">
          <h2 className="text-3xl font-bold mb-6">Ready to analyze your first document?</h2>
          <p className="text-xl mb-8 max-w-2xl mx-auto">
            Start using CivicLens today to get deeper insights into legislative policies and documents.
          </p>
          <Link href="/analyze">
            <Button size="lg" className="bg-teal text-secondary-300 hover:bg-white-100">
              Get Started Now
            </Button>
          </Link>
        </div>
      </section>
    </div>
    <Footer />
    </>
  );
}