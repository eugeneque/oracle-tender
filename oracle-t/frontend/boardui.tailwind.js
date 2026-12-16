import { readFileSync } from "node:fs";

/*
 * Тема BoardUI для Tailwind 3 (09.12.2026, ARCHITECTURE.md раздел 179).
 *
 * Компоненты BoardUI перенесены в src/boardui дословно — с классами Tailwind 4 и токенами их темы
 * (`bg-background-primary-default`, `text-body-medium`, `rounded-2lg`, `shadow-dropdown`…). Чтобы не
 * переписывать разметку, здесь при сборке читаются их же файлы темы — src/boardui/styles/theme.css и
 * typography.css (копии из репозитория BoardUI) и палитра Tailwind 4 (tw4/tailwind-theme.css, на неё
 * ссылаются токены), — и из них строятся:
 *   - CSS-переменные: тёмная тема BoardUI (`.dark`) — на `:root` (Сова по умолчанию тёмная), светлая
 *     (`:root` BoardUI) — на `:root[data-theme="light"]`;
 *   - расширение конфига: цвета токенов, типографика, скругления, тени, слои — с теми же именами классов;
 *   - утилиты Tailwind 4 без аналога в Tailwind 3 (`ease`, `bg-linear-to-b`, `min-w-(--trigger-width)`) и
 *     `@utility` BoardUI (кнопки, `button-press-motion`), развёрнутые из вложенного CSS.
 *
 * Одно сознательное отличие: акцент BoardUI (`accent-*`, у них — перекрашиваемый синий) — фирменный синий
 * Совы #185DF1. Остальные значения — как в оригинале.
 */

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

/** Тело блока `selector {…}` верхнего уровня (первого после `from`). */
function block(css, selector, from = 0) {
  const start = css.indexOf(`${selector} {`, from);
  if (start < 0) throw new Error(`boardui.tailwind: нет блока «${selector}»`);
  let depth = 0;
  for (let i = css.indexOf("{", start); i < css.length; i++) {
    if (css[i] === "{") depth++;
    else if (css[i] === "}" && --depth === 0) return { body: css.slice(css.indexOf("{", start) + 1, i), end: i };
  }
  throw new Error(`boardui.tailwind: блок «${selector}» не закрыт`);
}

/** `--имя: значение;` → объект (значения бывают многострочными). */
function decls(body) {
  const out = {};
  for (const match of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out[match[1]] = match[2].replace(/\s+/g, " ").trim();
  return out;
}

const theme = read("./src/boardui/styles/theme.css");
const typography = read("./src/boardui/styles/typography.css");
const tw4 = read("./src/boardui/styles/tw4/tailwind-theme.css");

const tw4Theme = decls(block(tw4, "@theme default").body);
const primitivesBlock = block(theme, "@theme");
const primitives = decls(primitivesBlock.body);
const light = decls(block(theme, ":root").body);
const dark = decls(block(theme, ".dark").body);
const inline = decls(block(theme, "@theme inline").body);
const typeRamp = decls(block(typography, "@theme").body);

// Фирменная шкала Совы (та же, что DARK_INDIGO в tailwind.config.js): 500 — #185DF1.
const SOVA_ACCENT = {
  50: "#f3f7fe", 100: "#e3ecfd", 200: "#c6d8fc", 300: "#9dbcfa", 400: "#4a82f5", 500: "#185df1",
  600: "#1550d0", 700: "#1149c4", 800: "#0f3b9b", 900: "#0c2c70", 950: "#031130",
};

// Палитра Tailwind 4 (OKLCH) — на неё ссылаются токены BoardUI; поверх — их правки палитры.
const palette = Object.fromEntries(Object.entries(tw4Theme).filter(([name]) => name.startsWith("--color-")));
const shared = { ...palette };
for (const [name, value] of Object.entries(primitives)) {
  if (name.startsWith("--color-accent-")) continue;
  if (/^--(color|radius|shadow|inset-shadow|button|input)-/.test(name)) shared[name] = value;
}
for (const [shade, hex] of Object.entries(SOVA_ACCENT)) shared[`--color-accent-${shade}`] = hex;
for (const name of ["--button-transition-ms", "--input-transition-ms"]) {
  const match = theme.match(new RegExp(`${name}\\s*:\\s*([^;]+);`));
  if (match) shared[name] = match[1].trim();
}
// Тени, у которых нет своего значения в BoardUI, — из Tailwind 4 (2xs, xs, 2xl).
for (const [name, value] of Object.entries(tw4Theme)) {
  if (name.startsWith("--shadow-") && !(name in shared)) shared[name] = value;
}

// Светлая тема: тени и всё прочее — из `@theme`/`:root`; тёмная — поверх них `.dark`.
const lightVars = { ...shared, ...light };
const darkVars = { ...shared, ...light, ...dark };

const colorNames = Object.keys(inline)
  .filter((name) => name.startsWith("--color-"))
  .map((name) => name.slice("--color-".length));
const colors = Object.fromEntries(colorNames.map((name) => [name, `var(--color-${name})`]));
colors.accent = Object.fromEntries(Object.keys(SOVA_ACCENT).map((shade) => [shade, `var(--color-accent-${shade})`]));

const fontSize = {};
for (const [name, value] of Object.entries(typeRamp)) {
  const match = name.match(/^--text-([\w-]+?)$/);
  if (!match || name.includes("--line-height") || name.includes("--letter-spacing") || name.includes("--font-weight")) continue;
  const key = match[1];
  fontSize[key] = [
    value,
    {
      lineHeight: typeRamp[`--text-${key}--line-height`],
      letterSpacing: typeRamp[`--text-${key}--letter-spacing`] === "0" ? "0em" : typeRamp[`--text-${key}--letter-spacing`],
      fontWeight: typeRamp[`--text-${key}--font-weight`],
    },
  ];
}

const borderRadius = {};
for (const name of Object.keys(shared)) {
  const match = name.match(/^--radius-([\w-]+)$/);
  if (match && !["sm", "md", "lg", "xl", "2xl", "3xl", "4xl", "xs"].includes(match[1])) borderRadius[match[1]] = `var(${name})`;
}

// Тени BoardUI новыми именами; sm/md/lg/xl Совы не трогаем — в перенесённых компонентах их нет.
const boxShadow = {};
for (const name of Object.keys(shared)) {
  const match = name.match(/^--shadow-([\w-]+)$/);
  if (match && !["sm", "md", "lg", "xl", "2xl"].includes(match[1])) boxShadow[match[1]] = `var(${name})`;
}

const buttonUtility = (kind) => ({
  [`.bg-button-${kind}`]: {
    position: "relative",
    isolation: "isolate",
    backgroundImage: `var(--gradient-button-${kind}-default)`,
    "&::before": {
      content: '""',
      position: "absolute",
      inset: "0",
      zIndex: "-1",
      pointerEvents: "none",
      borderRadius: "inherit",
      backgroundImage: `var(--gradient-button-${kind}-hover)`,
      opacity: "0",
      transition: "opacity var(--button-transition-ms) ease",
    },
    '&:hover:not(:disabled):not([aria-disabled="true"])::before': { opacity: "1" },
    '&:active:not(:disabled):not([aria-disabled="true"])': { backgroundImage: `var(--gradient-button-${kind}-active)` },
    '&:active:not(:disabled):not([aria-disabled="true"])::before': { opacity: "0" },
    '&:disabled, &[aria-disabled="true"]': { backgroundImage: `var(--gradient-button-${kind}-disabled)` },
    '&:disabled::before, &[aria-disabled="true"]::before': { display: "none" },
  },
});

export const boarduiExtend = {
  colors,
  fontSize,
  borderRadius,
  boxShadow,
  zIndex: { 100: "100", 110: "110", 120: "120", 130: "130" },
  // `font-sans` BoardUI — Inter (`--font-sans: var(--font-inter), …` в их теме); в Tailwind 3 он был системным
  // шрифтом, и кнопки BoardUI писались не тем шрифтом, что весь интерфейс (16.12.2026, раздел 207).
  fontFamily: { sans: ["Inter", "system-ui", "-apple-system", '"Segoe UI"', "sans-serif"] },
  opacity: { 15: "0.15" },
};

/** Плагин: переменные темы BoardUI и утилиты Tailwind 4, которых нет в Tailwind 3. */
export function boarduiPlugin({ addBase, addUtilities }) {
  addBase({
    ":root": darkVars,
    ':root[data-theme="light"]': lightVars,
    // Кадры — здесь, а не в theme.keyframes: Tailwind 3 выводит те только вместе с `animate-*` из темы.
    "@keyframes check-draw": { from: { strokeDashoffset: "1" }, to: { strokeDashoffset: "0" } },
  });
  addUtilities({
    // Tailwind 4: `ease` — функция по умолчанию, `bg-linear-to-*` — новое имя `bg-gradient-to-*`,
    // `min-w-(--x)` — короткая запись `min-w-[var(--x)]`.
    ".ease": { transitionTimingFunction: "ease" },
    // Tailwind 4: шаг `underline-offset-3` (у Tailwind 3 только 0/1/2/4/8) — подчёркивание `LinkButton`.
    ".underline-offset-3": { textUnderlineOffset: "3px" },
    ".bg-linear-to-b": { backgroundImage: "linear-gradient(to bottom, var(--tw-gradient-stops))" },
    ".min-w-\\(--trigger-width\\)": { minWidth: "var(--trigger-width)" },
    // Tailwind 4 красит `цвет/8` через color-mix; Tailwind 3 не умеет прозрачность у цвета из var() —
    // заглушки Skeleton (`bg-text-primary/8`) остались бы без фона.
    ".bg-text-primary\\/8": { backgroundColor: "color-mix(in oklab, var(--color-text-primary) 8%, transparent)" },
    ".button-press-motion": {
      transition:
        "background-color var(--button-transition-ms) ease, border-color var(--button-transition-ms) ease, " +
        "box-shadow var(--button-transition-ms) ease, color var(--button-transition-ms) ease, " +
        "transform 420ms cubic-bezier(0.4, 0, 0.2, 1)",
      '&:active:not(:disabled):not([aria-disabled="true"])': {
        transform: "scale(0.98)",
        transitionDuration: "150ms, 150ms, 150ms, 150ms, 220ms",
      },
      '&:disabled, &[aria-disabled="true"]': { transform: "none" },
      "@media (prefers-reduced-motion: reduce)": { transition: "none", transform: "none" },
    },
    ...buttonUtility("primary"),
    ...buttonUtility("danger"),
    // Галочка флажка прорисовывается штрихом (globals.css BoardUI).
    ".animate-check-draw": {
      strokeDasharray: "1",
      strokeDashoffset: "1",
      animation: "check-draw 200ms cubic-bezier(0.65, 0, 0.35, 1) forwards",
      "@media (prefers-reduced-motion: reduce)": { animation: "none", strokeDashoffset: "0" },
    },
  });
}
