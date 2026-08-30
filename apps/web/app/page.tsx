import Link from "next/link";

export default function DashboardPage() {
  return (
    <main className="mx-auto max-w-5xl px-6 py-16">
      <h1 className="text-2xl font-semibold">Trend Intelligence Platform</h1>
      <p className="mt-2 text-neutral-600">
        Client dashboard, trend detail, and opportunity views land here in
        Sprint 8 (§27). Sprint 1-2&apos;s onboarding + catalog screens are live:
      </p>
      <div className="mt-4 flex gap-3 text-sm">
        <Link href="/signup" className="underline">
          Signup
        </Link>
        <Link href="/login" className="underline">
          Login
        </Link>
        <Link href="/onboarding/org" className="underline">
          Org Setup
        </Link>
        <Link href="/onboarding/profile" className="underline">
          Business Profile
        </Link>
        <Link href="/catalog/upload" className="underline">
          Catalog Upload
        </Link>
        <Link href="/catalog" className="underline">
          Catalog Management
        </Link>
      </div>
    </main>
  );
}
