import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    // lib/theme.ts's dark-theme class-string constants (AppShell.tsx's
    // `t.card`, `t.page`, etc.) live here, outside app/ and components/ —
    // without this, Tailwind's JIT never sees those classes used anywhere
    // and drops them entirely, which is exactly what happened the first
    // time this rendered (page background stayed the light default).
    "./lib/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        // Set as CSS variables in app/layout.tsx via next/font/google.
        display: ["var(--font-display)", "system-ui", "sans-serif"],
        body: ["var(--font-body)", "system-ui", "sans-serif"],
      },
    },
  },
  plugins: [],
};
export default config;
