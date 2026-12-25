import Navbar from '../../components/Navbar';
import Footer from '../../components/Footer';

export interface PolicySection {
  heading: string;
  text?: string;
  items?: string[];
  /** A paragraph after the list. */
  note?: string;
}

interface PolicyPageProps {
  title: string;
  updated: string;
  sections: PolicySection[];
}

export default function PolicyPage({ title, updated, sections }: PolicyPageProps) {
  return (
    <>
      <Navbar />
      <main className="container mx-auto min-h-screen max-w-3xl px-4 py-12">
        <h1 className="text-4xl font-bold text-primary-800">{title}</h1>
        <p className="mb-8 mt-2 text-sm text-gray-600">Last updated: {updated}</p>
        <div className="space-y-6 rounded-lg bg-white p-8 leading-relaxed text-gray-700 shadow">
          {sections.map(({ heading, text, items, note }) => (
            <section key={heading}>
              <h2 className="mb-2 text-xl font-semibold text-gray-900">{heading}</h2>
              {text && <p>{text}</p>}
              {items && (
                <ul className="mt-2 list-disc space-y-1 pl-5">
                  {items.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              )}
              {note && <p className="mt-2">{note}</p>}
            </section>
          ))}
        </div>
      </main>
      <Footer />
    </>
  );
}
