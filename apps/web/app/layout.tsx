import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "@/components/Providers";
import { THEME_SCRIPT } from "@/lib/theme";

export const metadata: Metadata = {
  title: "Nexsys Trend Intelligence — Autonomous Market & Trend Discovery",
  description: "Next-generation trend intelligence platform powered by agentic web extraction and predictive scoring.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark h-full" data-theme="dark" suppressHydrationWarning>
      <head>
        {/* Light or dark before the first paint (lib/theme.ts), so a light page never flashes dark. */}
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="min-h-full bg-surface-base text-white flex flex-col antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
