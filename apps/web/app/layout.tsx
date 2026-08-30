import type { Metadata } from "next";

import { NavBar } from "@/components/NavBar";

import "./globals.css";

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
    <html lang="en">
      <body className="bg-neutral-50 text-neutral-900 antialiased">
        <NavBar />
        {children}
      </body>
    </html>
  );
}
