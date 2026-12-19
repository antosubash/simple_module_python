import { http } from '@inertiajs/core';
import { router } from '@inertiajs/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  isExcluded,
  readNativePrefixes,
  shouldInterceptNavigation,
  startSpaLinkInterception,
} from './spa-links';

const HERE = new URL('http://localhost:3000/p/who-we-are');
function anchor(html: string): HTMLAnchorElement {
  document.body.innerHTML = html;
  const el = document.body.querySelector('a');
  if (!el) throw new Error(`no anchor in ${html}`);
  return el;
}

afterEach(() => {
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('spa-links', () => {
  it('intercepts same-origin links/target=_self and rejects external, files, opt-outs, hashes, Puck, and excluded paths', () => {
    for (const html of [
      '<a href="/p/outputs">O</a>',
      '<a href="/">H</a>',
      '<a href="http://localhost:3000/p/faqs">F</a>',
      '<a href="/p/x" target="_self">H</a>',
    ]) {
      expect(shouldInterceptNavigation(anchor(html), HERE)).toBe(true);
    }
    for (const html of [
      '<a href="https://example.org/x">A</a>',
      '<a href="mailto:a@b.org">M</a>',
      '<a href="/media/report.pdf">P</a>',
      '<a href="/p/x" download>D</a>',
      '<a href="/p/x" target="_blank">N</a>',
      '<a href="/p/x" rel="external">E</a>',
      '<a href="/p/x" data-native-link>L</a>',
      '<a href="#">T</a>',
      '<a href="/p/who-we-are#team">S</a>',
      '<div data-puck-preview><a href="/p/outputs">O</a></div>',
      '<a>no href</a>',
    ]) {
      expect(shouldInterceptNavigation(anchor(html), HERE)).toBe(false);
    }
    expect(
      shouldInterceptNavigation(anchor('<a href="/legacy/a/b">L</a>'), HERE, ['/legacy/']),
    ).toBe(false);
    expect(shouldInterceptNavigation(anchor('<a href="/legacy2/x">x</a>'), HERE, '/legacy/')).toBe(
      true,
    );
    expect(
      shouldInterceptNavigation(anchor('<a href="/p/outputs">o</a>'), HERE, (u) =>
        u.pathname.startsWith('/p/'),
      ),
    ).toBe(false);
    expect([
      isExcluded(new URL('/api/users', HERE), '/api'),
      isExcluded(new URL('/api-docs', HERE), '/api/'),
    ]).toEqual([true, false]);
    expect([
      readNativePrefixes({ nativePrefixes: ['/legacy/'] }),
      readNativePrefixes(null),
    ]).toEqual([['/legacy/'], []]);
  });

  describe('interception and fallback lifecycle', () => {
    let stop: () => void;
    let visit: ReturnType<typeof vi.spyOn>;
    const click = (el: Element, init: MouseEventInit = {}) => {
      let prevented = false;
      const guard = (e: Event) => {
        prevented = e.defaultPrevented;
        e.preventDefault();
      };
      window.addEventListener('click', guard);
      el.dispatchEvent(
        new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ...init }),
      );
      window.removeEventListener('click', guard);
      return prevented;
    };

    beforeEach(() => {
      window.history.pushState({}, '', '/p/who-we-are');
      visit = vi.spyOn(router, 'visit').mockImplementation(() => undefined);
      stop = startSpaLinkInterception({ exclude: ['/legacy/'] });
    });
    afterEach(() => stop());

    it('handles clicks, ignores prevented/modified/excluded links, and stops on teardown', () => {
      expect(click(anchor('<a href="/p/outputs">O</a>'))).toBe(true);
      expect(visit).toHaveBeenCalledWith('http://localhost:3000/p/outputs', expect.any(Object));
      document.body.innerHTML = '<a href="/p/next"><span id="inner">Go</span></a>';
      click(document.getElementById('inner') as Element);
      expect(visit).toHaveBeenCalledWith('http://localhost:3000/p/next', expect.any(Object));

      visit.mockClear();
      const handled = anchor('<a href="/p/outputs">O</a>');
      handled.addEventListener('click', (e) => e.preventDefault());
      click(handled);
      expect([
        click(anchor('<a href="/p/outputs">O</a>'), { metaKey: true }),
        click(anchor('<a href="/legacy/a">L</a>')),
      ]).toEqual([false, false]);
      expect(visit).not.toHaveBeenCalled();

      stop();
      expect(click(anchor('<a href="/p/outputs">O</a>'))).toBe(false);
      stop = () => undefined;
    });

    it('manages fallback lifecycle across interrupted visits and teardown', () => {
      type Cb = {
        onSuccess?: () => void;
        onCancel?: () => void;
        onFinish?: () => void;
        onHttpException?: () => boolean | undefined;
      };
      const loc = { href: 'http://localhost:3000/p/who-we-are' };
      vi.stubGlobal('location', loc);
      const visits: Cb[] = [];
      visit.mockImplementation((_u, o) => {
        const cur = o as Cb;
        const prev = visits.at(-1);
        visits.push(cur);
        prev?.onCancel?.();
        prev?.onFinish?.();
      });
      document.body.innerHTML = '<a id="a" href="/first">1</a><a id="b" href="/second-html">2</a>';
      document
        .getElementById('a')
        ?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      document
        .getElementById('b')
        ?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      expect([visits[0].onHttpException?.(), visits[1].onHttpException?.(), loc.href]).toEqual([
        undefined,
        false,
        'http://localhost:3000/second-html',
      ]);
      visits[1].onSuccess?.();
      expect(visits[1].onHttpException?.()).toBeUndefined();

      // Stopping interception while a visit is still in flight suppresses its fallback callback.
      visits.length = 0;
      document
        .getElementById('a')
        ?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
      expect(visits).toHaveLength(1);
      const beforeStop = loc.href;
      stop();
      stop = () => undefined;
      expect(visits[0].onHttpException?.()).toBeUndefined();
      expect(loc.href).toBe(beforeStop);
    });

    it('hard-navigates when consuming prefetched non-Inertia HTML', async () => {
      stop();
      visit.mockRestore();
      window.history.replaceState({}, '', '/p/who-we-are');
      const loc = new URL(window.location.href);
      vi.stubGlobal('location', loc);
      const ready = new Promise<void>((r) => router.once('navigate', () => r()));
      router.init({
        initialPage: {
          component: 'Home',
          props: { errors: {} },
          url: '/p/who-we-are',
          version: null,
          flash: {},
          rescuedProps: [],
        },
        resolveComponent: () => ({}),
        swapComponent: async () => {},
      });
      await ready;

      const req = vi.spyOn(http.getClient(), 'request').mockResolvedValue({
        status: 200,
        data: '<!doctype html><html><body>Legacy</body></html>',
        headers: { 'content-type': 'text/html' },
      });
      const off = router.on('httpException', () => false);
      try {
        router.prefetch('/legacy-page?view=full#details');
        await vi.waitFor(() =>
          expect(router.getCached('/legacy-page?view=full#details')).toMatchObject({
            inFlight: false,
          }),
        );
        stop = startSpaLinkInterception();
        const ev = new MouseEvent('click', { bubbles: true, cancelable: true });
        anchor('<a href="/legacy-page?view=full#details">L</a>').dispatchEvent(ev);
        expect(ev.defaultPrevented).toBe(true);
        await vi.waitFor(() =>
          expect(loc.href).toBe('http://localhost:3000/legacy-page?view=full#details'),
        );
        expect(req).toHaveBeenCalledTimes(1);
      } finally {
        off();
        router.cancelAll();
        router.flushAll();
      }
    });
  });
});
