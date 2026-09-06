import type { Metadata } from "next";
import { Inter, Plus_Jakarta_Sans } from "next/font/google";

import { NavBar } from "@/components/NavBar";

import "./globals.css";

// Plus Jakarta Sans carries the wordmark/headings on the new dark
// dashboard shell (components/AppShell.tsx) — its rounded, geometric
// terminals are what the reference design's "Trendline AI" wordmark and
// page headings actually use. Inter stays the body/UI face everywhere
// else (nav labels, buttons, paragraph text), same role it already had.
const jakarta = Plus_Jakarta_Sans({
  subsets: ["latin"],
  variable: "--font-display",
  weight: ["500", "700", "800"],
});
const inter = Inter({ subsets: ["latin"], variable: "--font-body" });

export const metadata: Metadata = {
  title: "Trend Intelligence Platform",
  description: "Catalog-aware trend relevance and recommended actions.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className={`${jakarta.variable} ${inter.variable}`}>
      <body className="bg-neutral-50 text-neutral-900 antialiased" style={{ fontFamily: "var(--font-body)" }}>
        <NavBar />
        {children}
      </body>
    </html>
  );
}
