/** Light and dark mode (docs/UX_SIMPLIFICATION_PLAN.md section 4).
 *
 * The app's colours are written as "white at some strength" (text-white/50, bg-white/[0.03], border-white/10...) and Tailwind v4 builds all
 * of them from the variable --color-white; the panels use --color-surface-*. app/globals.css redefines those variables under
 * html[data-theme="light"], so one attribute flips the whole app. The choice (system, light or dark) is kept per browser in localStorage;
 * "system" follows the device. THEME_SCRIPT runs in <head> before the first paint, so a light page never flashes dark. */

export type ThemeChoice = "system" | "light" | "dark";
export type Theme = "light" | "dark";

export const THEME_KEY = "theme";
export const CHOICES: ThemeChoice[] = ["system", "light", "dark"];

export function storedChoice(): ThemeChoice {
  try {
    const v = window.localStorage.getItem(THEME_KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system"; // storage blocked (private window, strict settings): follow the device
  }
}

export function resolve(choice: ThemeChoice): Theme {
  if (choice !== "system") return choice;
  return typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

export function apply(choice: ThemeChoice): Theme {
  const theme = resolve(choice);
  document.documentElement.dataset.theme = theme;
  document.documentElement.classList.toggle("dark", theme === "dark");
  try {
    if (choice === "system") window.localStorage.removeItem(THEME_KEY);
    else window.localStorage.setItem(THEME_KEY, choice);
  } catch {
    /* not remembered: the page still switches */
  }
  return theme;
}

/** Inline in <head> (app/layout.tsx): sets data-theme before anything is drawn. Dark when anything goes wrong. */
export const THEME_SCRIPT = `(function(){try{var c=localStorage.getItem("${THEME_KEY}");var t=c==="light"||c==="dark"?c:(window.matchMedia&&window.matchMedia("(prefers-color-scheme: light)").matches?"light":"dark");document.documentElement.dataset.theme=t;document.documentElement.classList.toggle("dark",t==="dark");}catch(e){document.documentElement.dataset.theme="dark";}})();`;
