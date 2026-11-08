"use client";

import React, { createContext, useContext, useEffect, useState } from "react";
import { Monitor, Moon, Sun } from "lucide-react";
import { apply, CHOICES, storedChoice, type Theme, type ThemeChoice } from "@/lib/theme";

const ThemeContext = createContext<{ choice: ThemeChoice; theme: Theme; setChoice: (c: ThemeChoice) => void }>({
  choice: "system", theme: "dark", setChoice: () => {},
});

export const useTheme = () => useContext(ThemeContext);

/** Holds the light/dark choice; the page itself is switched by the data-theme attribute (lib/theme.ts). */
export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [choice, setChoiceState] = useState<ThemeChoice>("system");
  const [theme, setTheme] = useState<Theme>("dark");

  useEffect(() => {
    const c = storedChoice();
    setChoiceState(c);
    setTheme(apply(c));
    const media = window.matchMedia?.("(prefers-color-scheme: light)");
    const follow = () => { if (storedChoice() === "system") setTheme(apply("system")); };
    media?.addEventListener?.("change", follow);
    return () => media?.removeEventListener?.("change", follow);
  }, []);

  const setChoice = (c: ThemeChoice) => {
    setChoiceState(c);
    setTheme(apply(c));
  };
  return <ThemeContext.Provider value={{ choice, theme, setChoice }}>{children}</ThemeContext.Provider>;
}

const ICON = { system: Monitor, light: Sun, dark: Moon } as const;
const LABEL = { system: "Theme: follow device", light: "Theme: light", dark: "Theme: dark" } as const;

/** One button: system -> light -> dark -> system. */
export function ThemeToggle({ className = "" }: { className?: string }) {
  const { choice, setChoice } = useTheme();
  const next = CHOICES[(CHOICES.indexOf(choice) + 1) % CHOICES.length];
  const Icon = ICON[choice];
  return (
    <button
      type="button"
      onClick={() => setChoice(next)}
      title={`${LABEL[choice]} (click for ${next})`}
      aria-label={`${LABEL[choice]}. Switch to ${next}`}
      className={`flex h-9 w-9 items-center justify-center rounded-xl bg-white/[0.04] border border-white/[0.08] text-white/60 hover:text-white transition-all ${className}`}
    >
      <Icon className="h-4 w-4" />
    </button>
  );
}
