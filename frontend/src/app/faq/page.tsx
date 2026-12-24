import Navbar from '../../../components/Navbar';
import Footer from '../../../components/Footer';

const FAQS = [
  {
    question: 'What does CivicLens do?',
    answer:
      'It extracts the text of a government or policy document and produces a summary, key findings, entities, dates, figures and topics.',
  },
  {
    question: 'Which files can I upload?',
    answer:
      'PDF files that contain text, and UTF-8 text files, up to 10 MB. Scanned PDFs are stored but cannot be analysed, because text recognition (OCR) is not available.',
  },
  {
    question: 'How accurate is the analysis?',
    answer:
      'It can be wrong or incomplete. Findings are dropped when their supporting quote is not in the document, but a real quote can still be misread. Check important points against the original.',
  },
  {
    question: 'Who can see my documents?',
    answer:
      'Other CivicLens users cannot open your documents or analyses. The people who operate this server have administrative access to its database and files.',
  },
  {
    question: 'Is my document sent to a third party?',
    answer:
      'Only when you run an analysis or ask a question. An analysis sends the extracted text to the configured AI provider (OpenAI). A question sends the passages that match it best. Searching sends nothing.',
  },
  {
    question: 'How do I get an account?',
    answer: 'Accounts are created by the administrator of your CivicLens server.',
  },
];

export default function FAQPage() {
  return (
    <>
      <Navbar />
      <main className="container mx-auto min-h-screen max-w-3xl px-4 py-12">
        <h1 className="mb-8 text-4xl font-bold text-primary-800">Frequently asked questions</h1>
        <dl className="space-y-6">
          {FAQS.map(({ question, answer }) => (
            <div key={question} className="rounded-lg bg-white p-6 shadow">
              <dt className="font-semibold text-gray-900">{question}</dt>
              <dd className="mt-2 text-gray-700">{answer}</dd>
            </div>
          ))}
        </dl>
      </main>
      <Footer />
    </>
  );
}
