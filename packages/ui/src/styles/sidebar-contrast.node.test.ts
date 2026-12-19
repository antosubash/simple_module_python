// Normal-size sidebar labels must meet WCAG AA, including account-row hover (#670).
// Also checks shipped @simple-module-py/ui sources avoid self-imports (GH #1245).
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { compile } from '@tailwindcss/node';
import postcss from 'postcss';
import { beforeAll, describe, expect, it } from 'vitest';
import { deriveBrandRamp } from '../lib/color';

const ROOT = resolve(__dirname, '../../../..');
const UI_SRC = resolve(__dirname, '..');
const SELF_IMPORT = /(?:from|import)\s*\(?\s*['"]@simple-module-py\/ui(?:\/[^'"]*)?['"]/;

/** OKLCH -> OKLab -> linear sRGB -> WCAG relative luminance. */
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

function shippedSources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) return shippedSources(full);
    return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [full] : [];
  });
}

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

let compiledCss = '';
beforeAll(async () => {
  const base = join(ROOT, 'packages/ui/src/styles');
  const compiler = await compile(readFileSync(join(base, 'globals.css'), 'utf8'), {
    base,
    onDependency() {},
  });
  compiledCss = compiler.build(['bg-primary', 'text-primary-text', 'text-primary-text-hover']);
});

function themeTokens(selector: string, brand?: string) {
  const values = new Map<string, string>();
  postcss.parse(compiledCss).walkRules((rule) => {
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

describe('sidebar & theme contrast + ui source guards', () => {
  it('keeps sidebar muted text at 4.5:1 on sidebar and hover, and dimmer than normal text', () => {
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

  it('keeps light and dark theme tokens at WCAG AA contrast (#1160, #1184)', () => {
    const light = themeTokens(':root');
    const dark = themeTokens('.dark');
    expect(
      ratio(light.get('--primary-foreground') as number, light.get('--primary') as number),
    ).toBeGreaterThanOrEqual(4.5);
    const color = readFileSync(join(ROOT, 'packages/ui/src/styles/theme.css'), 'utf8').match(
      /--primary: oklch\(([\d.]+) ([\d.]+) ([\d.]+)\)/,
    );
    expect(color).not.toBeNull();
    if (color) {
      expect(
        ratio(
          light.get('--primary-foreground') as number,
          luminance(+color[1], +color[2], +color[3], 0.9),
        ),
      ).toBeGreaterThanOrEqual(4.5);
    }
    expect(
      ratio(
        light.get('--sidebar-primary-foreground') as number,
        light.get('--sidebar-primary') as number,
      ),
    ).toBeGreaterThanOrEqual(4.5);
    expect(
      ratio(dark.get('--primary-foreground') as number, dark.get('--primary') as number),
    ).toBeGreaterThanOrEqual(4.5);
    for (const surface of ['--background', '--card', '--muted']) {
      const bg = dark.get(surface) as number;
      expect(ratio(dark.get('--muted-foreground') as number, bg), surface).toBeGreaterThanOrEqual(
        4.5,
      );
      expect(ratio(dark.get('--color-primary-text') as number, bg), surface).toBeGreaterThanOrEqual(
        4.5,
      );
      expect(
        ratio(dark.get('--color-primary-text-hover') as number, bg),
        surface,
      ).toBeGreaterThanOrEqual(4.5);
    }
  });

  it('keeps primary text in the configured brand palette for light and dark themes', () => {
    for (const selector of [':root', '.dark']) {
      const defaults = themeTokens(selector);
      const branded = themeTokens(selector, '#ff0000');
      for (const token of ['--color-primary-text', '--color-primary-text-hover']) {
        expect(branded.get(token)).toBeDefined();
        expect(branded.get(token)).not.toBe(defaults.get(token));
      }
    }
  });

  it('keeps shipped @simple-module-py/ui sources on relative self-imports', () => {
    const offenders = shippedSources(UI_SRC).filter((file) =>
      SELF_IMPORT.test(readFileSync(file, 'utf-8')),
    );
    expect(offenders.map((file) => file.slice(UI_SRC.length + 1))).toEqual([]);
  });
});
