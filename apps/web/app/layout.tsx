import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "@/components/Providers";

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
    <html lang="en" className="dark h-full">
      <body className="min-h-full bg-[#06080f] text-white flex flex-col antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
