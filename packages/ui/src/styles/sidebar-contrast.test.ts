// Normal-size sidebar labels must meet WCAG AA, including account-row hover (#670).
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { compile } from '@tailwindcss/node';
import postcss from 'postcss';
import { describe, expect, it } from 'vitest';
import { MOBILE_BAR_ACTIONS_SURFACE } from '../layouts/MobileBar';
import { deriveBrandRamp } from '../lib/color';

const ROOT = resolve(__dirname, '../../../..');

/** OKLCH → OKLab → linear sRGB → WCAG relative luminance. */
function luminance(lightness: number, chroma: number, hue: number, opacity = 1): number {
  const a = chroma * Math.cos((hue * Math.PI) / 180);
  const b = chroma * Math.sin((hue * Math.PI) / 180);
  const l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (lightness - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const rgb = [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
  const channels = rgb.map((linear) => {
    const clipped = Math.max(0, Math.min(1, linear));
    const encoded = clipped <= 0.0031308 ? 12.92 * clipped : 1.055 * clipped ** (1 / 2.4) - 0.055;
    const mixed = encoded * opacity + 1 - opacity;
    return mixed <= 0.04045 ? mixed / 12.92 : ((mixed + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

function cssFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    if (name === 'node_modules' || name.startsWith('.')) return [];
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return cssFiles(path);
    return name.endsWith('.css') ? [path] : [];
  });
}

/** Every shipped value of each `--color-app-sidebar*` token, as luminance. */
function sidebarTokens(): Map<string, number[]> {
  const tokens = new Map<string, number[]>();
  for (const root of ['packages', 'modules']) {
    for (const path of cssFiles(join(ROOT, root))) {
      const css = readFileSync(path, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
      for (const [, name, value] of css.matchAll(/--color-(app-sidebar[\w-]*):\s*([^;]+);/g)) {
        const match = value.trim().match(/^oklch\(([\d.]+) ([\d.]+) ([\d.]+)\)$/);
        expect(match, `unsupported sidebar colour in ${path}: ${value}`).not.toBeNull();
        if (!match) continue;
        const list = tokens.get(name) ?? [];
        list.push(luminance(Number(match[1]), Number(match[2]), Number(match[3])));
        tokens.set(name, list);
      }
    }
  }
  return tokens;
}

const ratio = (fg: number, bg: number) => (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05);

describe('sidebar text contrast', () => {
  it('converts reference colours correctly', () => {
    expect(luminance(0, 0, 0)).toBeCloseTo(0);
    expect(luminance(1, 0, 0)).toBeCloseTo(1);
    // Neutral OKLab lightness is the cube root of linear luminance.
    expect(luminance(0.5, 0, 0)).toBeCloseTo(0.125);
  });

  it('keeps muted text at 4.5:1 on the sidebar and its hover, and dimmer than normal text', () => {
    const tokens = sidebarTokens();
    const muted = tokens.get('app-sidebar-text-muted') ?? [];
    const normal = tokens.get('app-sidebar-text') ?? [];
    expect(muted.length).toBeGreaterThan(0);
    for (const background of ['app-sidebar', 'app-sidebar-hover']) {
      for (const bg of tokens.get(background) ?? []) {
        for (const fg of muted) {
          expect(ratio(fg, bg)).toBeGreaterThanOrEqual(4.5);
          for (const n of normal) expect(fg).toBeLessThan(n);
        }
      }
    }
  });
});

it('keeps dark muted text at AA contrast on the page, cards and muted surfaces (#1160)', async () => {
  const tokens = await themeTokens('.dark');
  const fg = tokens.get('--muted-foreground');
  expect(fg).toBeDefined();
  for (const surface of ['--background', '--card', '--muted']) {
    const bg = tokens.get(surface);
    expect(bg).toBeDefined();
    expect(ratio(fg as number, bg as number), surface).toBeGreaterThanOrEqual(4.5);
  }
});

// Read the compiled theme, so these checks cover the values Tailwind emits.
async function themeTokens(selector: string, brand?: string, extraClasses: string[] = []) {
  const base = join(ROOT, 'packages/ui/src/styles');
  const compiler = await compile(readFileSync(join(base, 'globals.css'), 'utf8'), {
    base,
    onDependency() {},
  });
  const values = new Map<string, string>();
  postcss
    .parse(
      compiler.build([
        'bg-primary',
        'text-primary-text',
        'text-primary-text-hover',
        ...extraClasses,
      ]),
    )
    .walkRules((rule) => {
      if (
        !rule.selector
          .split(',')
          .map((s) => s.trim())
          .some((s) => s === ':root' || s === selector)
      )
        return;
      rule.walkDecls((decl) => {
        values.set(decl.prop, decl.value);
      });
    });
  if (brand) {
    for (const [name, value] of Object.entries(deriveBrandRamp(brand) ?? {}))
      values.set(name, value);
  }
  const tokens = new Map<string, number>();
  for (const [name, raw] of values) {
    let value = raw;
    let reference = value.match(/^var\((--[\w-]+)\)$/);
    while (reference) {
      value = values.get(reference[1]) ?? '';
      reference = value.match(/^var\((--[\w-]+)\)$/);
    }
    const color = value.match(/^oklch\(([\d.]+) ([\d.]+) ([\d.]+)\)$/);
    if (color) tokens.set(name, luminance(+color[1], +color[2], +color[3]));
  }
  return tokens;
}

it.each([':root', '.dark'])(
  'keeps primary text in the configured brand palette on %s',
  async (selector) => {
    const defaults = await themeTokens(selector);
    const branded = await themeTokens(selector, '#ff0000');
    for (const token of ['--color-primary-text', '--color-primary-text-hover']) {
      expect(branded.get(token)).toBeDefined();
      expect(branded.get(token)).not.toBe(defaults.get(token));
    }
  },
);

it('keeps light primary buttons and active sidebar text at AA, including button hover (#1184)', async () => {
  const tokens = await themeTokens(':root');
  const fg = tokens.get('--primary-foreground') as number;
  const bg = tokens.get('--primary') as number;
  expect(fg).toBeDefined();
  expect(bg).toBeDefined();
  expect(ratio(fg, bg)).toBeGreaterThanOrEqual(4.5);
  // Button hover is bg-primary/90, composited over a white card.
  const color = readFileSync(join(ROOT, 'packages/ui/src/styles/theme.css'), 'utf8').match(
    /--primary: oklch\(([\d.]+) ([\d.]+) ([\d.]+)\)/,
  );
  expect(color).not.toBeNull();
  if (color)
    expect(ratio(fg, luminance(+color[1], +color[2], +color[3], 0.9))).toBeGreaterThanOrEqual(4.5);
  expect(
    ratio(
      tokens.get('--sidebar-primary-foreground') as number,
      tokens.get('--sidebar-primary') as number,
    ),
  ).toBeGreaterThanOrEqual(4.5);
  // Dark mode primary pill & inverted active sidebar badge (--primary on --primary-foreground)
  const darkTokens = await themeTokens('.dark');
  expect(
    ratio(darkTokens.get('--primary-foreground') as number, darkTokens.get('--primary') as number),
  ).toBeGreaterThanOrEqual(4.5);
});

it('keeps dark primary text at AA on settings surfaces, including selected rows (#1184)', async () => {
  const tokens = await themeTokens('.dark');
  const fg = tokens.get('--color-primary-text') as number;
  expect(fg).toBeDefined();
  for (const name of ['--background', '--card', '--muted']) {
    const bg = tokens.get(name) as number;
    expect(bg).toBeDefined();
    expect(ratio(fg, bg), name).toBeGreaterThanOrEqual(4.5);
    expect(
      ratio(tokens.get('--color-primary-text-hover') as number, bg),
      name,
    ).toBeGreaterThanOrEqual(4.5);
    expect(ratio(fg, bg * 0.9 + luminance(0.59, 0.14, 158) * 0.1), name).toBeGreaterThanOrEqual(
      4.5,
    );
  }
});

it('keeps MobileBar scoped topbar.actions text and input contrast at WCAG thresholds (#1466)', async () => {
  const base = await themeTokens(':root', undefined, MOBILE_BAR_ACTIONS_SURFACE.split(' '));
  const scoped = new Map<string, number>();
  for (const token of MOBILE_BAR_ACTIONS_SURFACE.split(' ')) {
    const match = token.match(/^\[(--[\w-]+):var\((--[\w-]+)\)\]$/);
    if (!match) continue;
    const lum = base.get(match[2]);
    expect(lum, `missing base token ${match[2]} for ${match[1]}`).toBeDefined();
    scoped.set(match[1], lum as number);
  }
  const bg = scoped.get('--background') as number;
  expect(ratio(scoped.get('--foreground') as number, bg)).toBeGreaterThanOrEqual(4.5);
  expect(ratio(scoped.get('--muted-foreground') as number, bg)).toBeGreaterThanOrEqual(4.5);
  expect(
    ratio(scoped.get('--accent-foreground') as number, scoped.get('--accent') as number),
  ).toBeGreaterThanOrEqual(4.5);
  expect(
    ratio(scoped.get('--primary-foreground') as number, scoped.get('--primary') as number),
  ).toBeGreaterThanOrEqual(4.5);
  expect(ratio(scoped.get('--color-primary-text') as number, bg)).toBeGreaterThanOrEqual(4.5);
  // WCAG 1.4.11 non-text contrast for form control boundaries on bg-app-sidebar.
  const inputLum = scoped.get('--input') as number;
  expect(ratio(inputLum, bg)).toBeGreaterThanOrEqual(3.0);
  // Dark-mode Input composites `dark:bg-input/30` over the sidebar surface.
  const darkInputBg = bg * 0.7 + inputLum * 0.3;
  expect(ratio(scoped.get('--muted-foreground') as number, darkInputBg)).toBeGreaterThanOrEqual(
    4.5,
  );
  expect(scoped.get('--muted-foreground') as number).toBeLessThan(
    scoped.get('--foreground') as number,
  );
});
