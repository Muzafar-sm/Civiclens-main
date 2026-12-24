export interface TextPart {
  text: string;
  marked: boolean;
}

/**
 * Mark the words of the query that occur in the passage exactly as typed.
 * The API also matches other word forms but does not say where, so those stay
 * unmarked rather than guessed.
 */
export function markQueryWords(passage: string, query: string): TextPart[] {
  const words = query
    .replace(/(^|\s)-\S+/g, " ") // excluded words
    .replace(/\bOR\b/g, " ")
    .match(/[\p{L}\p{M}\p{N}]+(?:[.,/-][\p{L}\p{M}\p{N}]+)*/gu);
  if (!words) return [{ text: passage, marked: false }];
  const longestFirst = [...new Set(words)].sort((a, b) => b.length - a.length);
  // A full stop is the only character in these words with a meaning in a pattern.
  const escaped = longestFirst.map((word) => word.replace(/\./g, "\\."));
  const pattern = new RegExp(
    `(?<![\\p{L}\\p{M}\\p{N}])(${escaped.join("|")})(?![\\p{L}\\p{M}\\p{N}])`,
    "giu"
  );
  // split() with one group puts the matches at the odd positions.
  return passage
    .split(pattern)
    .map((text, index) => ({ text, marked: index % 2 === 1 }))
    .filter((part) => part.text);
}

/** Split text at a range given in Unicode characters. Null if it does not fit. */
export function splitAtRange(
  text: string,
  start: string | null,
  end: string | null
): [string, string, string] | null {
  if (!start || !end) return null;
  const from = Number(start);
  const to = Number(end);
  // JavaScript counts some characters, such as emoji, as two.
  const characters = Array.from(text);
  if (!Number.isInteger(from) || !Number.isInteger(to)) return null;
  if (from < 0 || to <= from || to > characters.length) return null;
  return [
    characters.slice(0, from).join(""),
    characters.slice(from, to).join(""),
    characters.slice(to).join(""),
  ];
}
