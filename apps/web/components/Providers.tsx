"use client";

import { ClerkProvider } from "@clerk/nextjs";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React, { useState } from "react";
import { ThemeProvider, useTheme } from "@/components/ThemeToggle";

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 1000 * 30, // 30 seconds
            refetchOnWindowFocus: false,
          },
        },
      })
  );

  // @clerk/themes' `dark` baseTheme doesn't typecheck against this
  // @clerk/nextjs major version yet (only a canary release of
  // @clerk/themes targets it as of 2026-09-24) — themed via `variables`
  // directly instead, cast past the excess-property check since this
  // version's bundled type declarations are missing several real,
  // documented Clerk variables (confirmed at runtime, not guessed —
  // see below).
  //
  // Root-caused the real bug found 2026-09-26 by reading computed
  // styles directly: colorBackground correctly darkens the card
  // (rgb(11,15,26) measured), but Clerk's LABEL text still rendered at
  // its light-theme default, rgb(33,33,38) — near-black text on a now-
  // near-black card, invisible until selected/highlighted. colorText/
  // colorTextSecondary are what control that (confirmed by the same
  // computed-style check after adding them below). colorInputBackground/
  // colorInputText, by contrast, measured as NOT taking effect on the
  // actual <input> nodes in this Clerk version — left in since they're
  // harmless if unsupported, but the input fields stay Clerk's default
  // white-with-dark-text, which is already readable (just not dark-
  // themed) so isn't chased further here.
  return (
    <ThemeProvider>
      <ThemedClerk>
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
      </ThemedClerk>
    </ThemeProvider>
  );
}

const CLERK_VARIABLES = {
  dark: {
    colorPrimary: "#2dd4bf",
    colorBackground: "#0b0f1a",
    colorInputBackground: "#161b22",
    colorInputText: "#f5f5f5",
    colorText: "#f5f5f5",
    colorTextSecondary: "rgba(245,245,245,0.7)",
  },
  light: {
    colorPrimary: "#0f766e",
    colorBackground: "#ffffff",
    colorInputBackground: "#f4f6fa",
    colorInputText: "#0f172a",
    colorText: "#0f172a",
    colorTextSecondary: "rgba(15,23,42,0.7)",
  },
} as Record<string, Record<string, string>>;

/** The sign-in widget in the page's theme (light or dark, components/ThemeToggle.tsx). */
function ThemedClerk({ children }: { children: React.ReactNode }) {
  const { theme } = useTheme();
  return <ClerkProvider appearance={{ variables: CLERK_VARIABLES[theme] }}>{children}</ClerkProvider>;
}
