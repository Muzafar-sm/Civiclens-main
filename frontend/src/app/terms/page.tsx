import PolicyPage, { type PolicySection } from '@/components/PolicyPage';

// The limits match the software; the rules on age and use of the AI follow
// https://aistudio.google.com/docs/terms, read on 25 December 2026.
const SECTIONS: PolicySection[] = [
  {
    heading: '1. Agreement',
    text: 'These terms apply between you and the organisation that runs this CivicLens server, called "the operator" here. By using CivicLens you accept them. If you do not accept them, do not use it.',
  },
  {
    heading: '2. What CivicLens does',
    text: 'CivicLens extracts the text of documents that you upload, lets you search it, and uses an AI service, Google Gemini, to write analyses and to answer questions about it.',
  },
  {
    heading: '3. Your account',
    text: 'The administrator of this server creates accounts. You must be at least 18 years old.',
    items: [
      'Keep your password secret and do not share your account.',
      'You are responsible for what is done with your account.',
      'Tell the administrator at once if you think someone else has used it.',
    ],
  },
  {
    heading: '4. Your documents',
    text: 'Your documents remain yours. You allow the operator to store and process them, and to send their text to Google, only as needed to provide CivicLens. The Privacy Policy describes what is sent and when.',
    items: [
      'Upload only documents that you have the right to use in this way.',
      'Do not analyse or ask about confidential documents, or documents with personal data, unless the operator has confirmed that this server may be used for them.',
    ],
  },
  {
    heading: '5. AI results can be wrong',
    text: 'Analyses and answers are written by AI. They can be wrong, incomplete or misleading. CivicLens checks that a quotation occurs in the document, not that it was understood correctly.',
    items: [
      'Check important points against the original document.',
      'Do not rely on the results as legal, financial, medical or other professional advice.',
      'You are responsible for how you use and share the results.',
    ],
  },
  {
    heading: '6. Acceptable use',
    text: 'You may not:',
    items: [
      'break the law or the rights of others;',
      "try to reach other users' data, or get around security or usage limits;",
      'upload malicious files, or disturb or overload the service;',
      "use the AI in a way that Google's Generative AI Prohibited Use Policy forbids, or to develop competing AI models.",
    ],
  },
  {
    heading: '7. Limits and availability',
    text: 'File size, storage, document length, and the number of analyses and questions per day are limited. CivicLens and Google Gemini can be interrupted, changed or stopped. Keep your own copies of your documents.',
  },
  {
    heading: '8. Ending your use',
    text: 'You can stop at any time and delete your documents. The operator can block an account that breaks these terms or puts the service at risk. Blocking an account does not delete its documents; ask the administrator to do that.',
  },
  {
    heading: '9. Warranty and liability',
    text: 'CivicLens is provided as it is, without a promise that it is free of errors or fit for a particular purpose. As far as the law allows, the operator is not liable for indirect losses, or for decisions based on AI results. Nothing here limits liability or rights that the law does not allow to be limited.',
  },
  {
    heading: '10. Governing law',
    text: 'The law of the country where the operator is established applies, together with any consumer rights that you have where you live.',
  },
  {
    heading: '11. Changes and contact',
    text: 'The operator can change these terms. The date at the top shows the latest version. Send questions to the administrator who created your account.',
  },
];

export default function TermsPage() {
  return <PolicyPage title="Terms and Conditions" updated="25 December 2026" sections={SECTIONS} />;
}
