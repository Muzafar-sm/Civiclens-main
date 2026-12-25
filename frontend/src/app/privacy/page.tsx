import PolicyPage, { type PolicySection } from '@/components/PolicyPage';

// Each statement describes what the software does. Update it with the software.
// Google's part: https://aistudio.google.com/docs/terms, read on 25 December 2026.
const SECTIONS: PolicySection[] = [
  {
    heading: 'What this covers',
    text: 'CivicLens analyses documents that you upload. This page describes what the software stores and where it is sent. The organisation that runs this server is responsible for your data; the administrator who created your account can tell you who that is.',
  },
  {
    heading: 'What is stored',
    items: [
      'Your email address, and your password as a one-way hash.',
      'The documents you upload, their extracted text, analyses, questions and answers.',
      'A record of sign-ins, analysis requests, questions, deletions and account changes, without the text of documents or questions.',
      'The browser description sent with each sign-in, kept with the session.',
      'After failed sign-ins, a scrambled form of the network address and email, used to block password guessing.',
    ],
  },
  {
    heading: 'What is sent to Google',
    text: 'CivicLens uses Google Gemini to analyse documents and answer questions. Uploading, reading and searching documents sends nothing to Google. Two actions do:',
    items: [
      'Running an analysis sends the full extracted text of that document.',
      'Asking a question sends the question and up to eight matching passages from your documents.',
    ],
    note: 'CivicLens does not add your name, email address or password. If the document or question contains personal details, those are sent with it.',
  },
  {
    heading: 'What Google does with it',
    text: 'That depends on the Gemini plan of this server. Ask your administrator which one it uses.',
    items: [
      'Paid plan: Google says that it does not use the text or the answers to improve its products. It keeps them for a limited time to detect abuse and to meet legal duties.',
      'Free plan: Google uses the text and the answers to improve its products, and people may read them. In the European Economic Area, Switzerland and the United Kingdom, Google applies the rules of the paid plan.',
    ],
    note: 'Google may process the text in any country where it or its agents have facilities. Unless your administrator has confirmed the paid plan, analyse and ask about documents only if they are already public. Never send a document that may not leave your organisation.',
  },
  {
    heading: 'Who can see your documents',
    text: 'Other users of this server cannot. The people who operate the server have technical access to its database, files and backups.',
  },
  {
    heading: 'How long data is kept',
    text: 'Data is kept until you delete it. Deleting a document also deletes its analyses and every answer that quotes it. Deleted data remains in backups until those backups are removed. The activity record stays after a deletion. Deleting something here does not delete what was already sent to Google.',
  },
  {
    heading: 'Cookies',
    text: 'CivicLens sets one cookie, which keeps you signed in. It does not track you and is not shared.',
  },
  {
    heading: 'Your requests',
    text: 'To get a copy of your data, correct it or close your account, contact the administrator who created your account.',
  },
  {
    heading: 'Changes',
    text: 'This page changes when the software or the AI service changes. The date at the top shows the latest version.',
  },
];

export default function PrivacyPage() {
  return <PolicyPage title="Privacy Policy" updated="25 December 2026" sections={SECTIONS} />;
}
