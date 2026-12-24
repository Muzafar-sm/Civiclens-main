import Navbar from '../../../components/Navbar';
import Footer from '../../../components/Footer';

// Each statement describes what the software does. Update it with the software.
const SECTIONS = [
  {
    heading: 'What this covers',
    text: 'CivicLens analyses documents that you upload. This page describes what the software stores and where it is sent. The organisation that runs this server is responsible for your data; the administrator who created your account can tell you who that is.',
    items: [],
  },
  {
    heading: 'What is stored',
    text: '',
    items: [
      'Your email address, and your password as a one-way hash.',
      'The documents you upload, their extracted text, analyses, questions and answers.',
      'A record of sign-ins, uploads for analysis, questions, deletions and account changes, without the text of documents or questions.',
      'The browser description sent with each sign-in, kept with the session.',
      'After failed sign-ins, a scrambled form of the network address and email, used to block password guessing.',
    ],
  },
  {
    heading: 'What is sent to OpenAI',
    text: 'Uploading, reading and searching documents sends nothing to other companies. Two actions do:',
    items: [
      'Running an analysis sends the full extracted text of that document to OpenAI.',
      'Asking a question sends the question and up to eight matching passages from your documents.',
    ],
  },
  {
    heading: null,
    text: 'OpenAI states that it does not use this data to train its models by default and keeps it for up to 30 days to detect abuse. Do not analyse or ask about documents that may not leave your organisation.',
    items: [],
  },
  {
    heading: 'Who can see your documents',
    text: 'Other users of this server cannot. The people who operate the server have technical access to its database, files and backups.',
    items: [],
  },
  {
    heading: 'How long data is kept',
    text: 'Data is kept until you delete it. Deleting a document also deletes its analyses and every answer that quotes it. Deleted data remains in backups until those backups are removed. The activity record stays after a deletion.',
    items: [],
  },
  {
    heading: 'Cookies',
    text: 'CivicLens sets one cookie, which keeps you signed in. It does not track you and is not shared.',
    items: [],
  },
  {
    heading: 'Your requests',
    text: 'To get a copy of your data, correct it or close your account, contact the administrator who created your account.',
    items: [],
  },
];

export default function PrivacyPage() {
  return (
    <>
      <Navbar />
      <main className="container mx-auto min-h-screen max-w-3xl px-4 py-12">
        <h1 className="mb-8 text-4xl font-bold text-primary-800">Privacy Policy</h1>
        <div className="space-y-6 rounded-lg bg-white p-8 leading-relaxed text-gray-700 shadow">
          {SECTIONS.map(({ heading, text, items }) => (
            <section key={text || heading}>
              {heading && <h2 className="mb-2 text-xl font-semibold text-gray-900">{heading}</h2>}
              {text && <p>{text}</p>}
              {items.length > 0 && (
                <ul className="mt-2 list-disc space-y-1 pl-5">
                  {items.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              )}
            </section>
          ))}
        </div>
      </main>
      <Footer />
    </>
  );
}
