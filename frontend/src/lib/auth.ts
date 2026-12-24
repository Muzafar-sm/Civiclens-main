const PROTECTED_PREFIXES = ["/dashboard", "/documents", "/analyze", "/search", "/ask"];

export const DEFAULT_SIGNED_IN_PATH = "/dashboard";

export function isProtectedPath(pathname: string): boolean {
  return PROTECTED_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`)
  );
}

/** Only same-site paths are followed after login; anything else goes home. */
export function safeNextPath(raw: string | null | undefined): string {
  if (!raw || !raw.startsWith("/")) return DEFAULT_SIGNED_IN_PATH;
  const base = "http://app.invalid";
  let url: URL;
  try {
    url = new URL(raw, base);
  } catch {
    return DEFAULT_SIGNED_IN_PATH;
  }
  // The second check covers "/.//evil.com", which normalises to "//evil.com".
  if (url.origin !== base || !isProtectedPath(url.pathname)) {
    return DEFAULT_SIGNED_IN_PATH;
  }
  return `${url.pathname}${url.search}${url.hash}`;
}

export function loginPath(currentPath: string): string {
  return `/login?next=${encodeURIComponent(currentPath)}`;
}
