/**
 * The session's CSRF token as the client sees it: the `csrfToken` shared prop
 * the server sends to signed-in sessions (#504). Tracked from Inertia's
 * `navigate`/`success` events, with the page embedded in the document as the
 * fallback before the first event fires.
 */
import { router } from '@inertiajs/react';

// undefined = no page event seen yet (use the embedded page); null = page has no token.
let current: string | null | undefined;
// The document's embedded page never changes: parse it once per distinct text.
let embedded: { text: string; token: string | null; signedIn: boolean } | null = null;
// Same rule as `current`: undefined = no page event seen yet.
let signedIn: boolean | undefined;

function tokenOf(page: unknown): string | null {
  const value = (page as { props?: { csrfToken?: unknown } } | null)?.props?.csrfToken;
  return typeof value === 'string' && value ? value : null;
}

function signedInOf(page: unknown): boolean {
  const auth = (page as { props?: { auth?: { isAuthenticated?: unknown } } } | null)?.props?.auth;
  return auth?.isAuthenticated === true;
}

/** The page embedded in the document, or null when there is none. */
function embeddedPage() {
  if (typeof document === 'undefined') return null;
  const text = document.querySelector('script[data-page][type="application/json"]')?.textContent;
  if (!text) return null;
  if (embedded?.text !== text) {
    try {
      const page = JSON.parse(text);
      embedded = { text, token: tokenOf(page), signedIn: signedInOf(page) };
    } catch {
      embedded = { text, token: null, signedIn: false };
    }
  }
  return embedded;
}

/** Whether the current page was rendered for a signed-in user. Needs no Inertia context. */
export function pageIsSignedIn(): boolean {
  return signedIn ?? embeddedPage()?.signedIn ?? false;
}

/** Override the tracked token (tests; a page that receives its own token prop). `undefined` re-enables the embedded-page fallback. */
export function setCsrfToken(token: string | null | undefined): void {
  current = token;
}

/** The current page's `csrfToken`, or null when the server sent none (anonymous). */
export function currentCsrfToken(): string | null {
  if (current !== undefined) return current;
  return embeddedPage()?.token ?? null;
}

try {
  if (typeof window !== 'undefined' && typeof router?.on === 'function') {
    const track = (event: { detail: { page: unknown } }) => {
      current = tokenOf(event.detail.page);
      signedIn = signedInOf(event.detail.page);
    };
    router.on('navigate', track);
    router.on('success', track);
  }
} catch {
  // A test double of @inertiajs/react without `router`; the DOM fallback still works.
}
