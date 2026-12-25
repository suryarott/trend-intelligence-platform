"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AppShell } from "@/components/AppShell";
import { GlassCard } from "@/components/GlassCard";
import { ApiError, Billing, BillingPlan, BillingUsage, getBilling, openBillingPortal, startCheckout } from "@/lib/api";
import { useRequireSession } from "@/lib/session";
import { CreditCard, Loader2 } from "lucide-react";

const PAYING = new Set(["active", "past_due"]);

function day(iso: string | null): string {
  return iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }) : "";
}

/** One limit of the plan: what is used of it, as a bar that turns amber near the limit and rose at it. */
function UsageBar({ label, usage }: { label: string; usage: BillingUsage }) {
  const share = usage.limit > 0 ? Math.min(1, usage.used / usage.limit) : 1;
  const tone = share >= 1 ? "bg-rose-400" : share >= 0.8 ? "bg-amber-400" : "bg-teal-400";
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs text-white/60">
        <span>{label}</span>
        <span className="font-mono text-white/80">{usage.used} of {usage.limit}</span>
      </div>
      <div className="h-2 rounded-full bg-white/[0.06]" role="meter" aria-label={label} aria-valuenow={usage.used} aria-valuemin={0} aria-valuemax={usage.limit}>
        <div className={`h-2 rounded-full ${tone}`} style={{ width: `${share * 100}%` }} />
      </div>
    </div>
  );
}

/** Why the page needs attention, if it does: a lapsed subscription or pilot, a failed payment, or a pilot's end date. */
function StatusNotice({ billing }: { billing: Billing }) {
  if (billing.access === "lapsed") {
    const what = billing.billing_status === "canceled" ? "Your subscription has ended" : `Your pilot ended on ${day(billing.trial_ends_at)}`;
    return (
      <GlassCard className="border-rose-400/30 p-4 text-sm text-rose-200">
        {what}. Your data is kept, but trends, forecasts and alerts are paused and nothing new can be added. Choose a plan below to carry on.
      </GlassCard>
    );
  }
  if (billing.access === "grace") {
    return (
      <GlassCard className="border-amber-400/30 p-4 text-sm text-amber-100">
        Your last payment didn&apos;t go through. It will be retried automatically; {billing.can_manage ? "update your card with Manage subscription." : "please check your payment method."}
      </GlassCard>
    );
  }
  if (billing.plan === "pilot" && billing.trial_ends_at) {
    // Past its end but not lapsed: this server cannot take payments yet, so the pilot carries on (apps/api/app/plans.py).
    if (new Date(billing.trial_ends_at) <= new Date()) {
      return <GlassCard className="p-4 text-sm text-white/70">Your pilot is still running. We&apos;ll contact you before anything changes.</GlassCard>;
    }
    return <GlassCard className="p-4 text-sm text-white/70">Your pilot runs until {day(billing.trial_ends_at)}. Choose a plan before then to keep everything running.</GlassCard>;
  }
  return null;
}

/** A plan a client can buy: its limits, and the one action that fits (current, choose, or why not). */
function PlanCard({ plan, billing, canBuy, busy, onChoose }: { plan: BillingPlan; billing: Billing; canBuy: boolean; busy: boolean; onChoose: () => void }) {
  const current = plan.key === billing.plan && billing.access !== "lapsed";
  const subscribed = PAYING.has(billing.billing_status);
  let action: React.ReactNode;
  if (current) action = <span className="text-xs font-semibold text-teal-300">Current plan</span>;
  else if (subscribed) action = <span className="text-xs text-white/45">{billing.can_manage ? "Switch with Manage subscription" : "Contact us to switch"}</span>;
  else if (!plan.purchasable) action = <span className="text-xs text-white/45">Contact us to subscribe</span>;
  else if (!canBuy) action = <span className="text-xs text-white/45">An admin of your team can subscribe</span>;
  else action = (
    <button type="button" onClick={onChoose} disabled={busy} className="inline-flex items-center gap-2 rounded-lg bg-teal-400 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-teal-300 disabled:opacity-50">
      {busy && <Loader2 className="h-4 w-4 animate-spin" />} Choose {plan.name}
    </button>
  );
  return (
    <GlassCard data-plan={plan.key} className={`flex flex-col gap-3 p-5 ${current ? "border-teal-400/40" : ""}`}>
      <h3 className="text-base font-bold text-white">{plan.name}</h3>
      <ul className="space-y-1 text-xs text-white/65">
        <li>{plan.products} products tracked</li>
        <li>Competitor prices for {plan.price_tracked} products</li>
        <li>{plan.users} {plan.users === 1 ? "user" : "users"}</li>
      </ul>
      <div className="mt-auto pt-2">{action}</div>
    </GlassCard>
  );
}

/** The organisation's plan, what it uses of each limit, and the way to subscribe or manage the subscription (apps/api app/routers/billing.py).
 *  Payment happens on the provider's own page (Stripe for US, Razorpay for India); its events update the plan, so after paying the page
 *  may need a moment to show it. */
export default function BillingPage() {
  const { session, ready } = useRequireSession();
  const [billing, setBilling] = useState<Billing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [justPaid, setJustPaid] = useState(false);
  const isAdmin = session?.role === "client_admin";

  const load = useCallback(async () => {
    if (!session) return;
    try {
      setBilling(await getBilling(session.accessToken));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load your plan.");
    }
  }, [session]);

  useEffect(() => {
    if (ready) load();
  }, [ready, load]);

  useEffect(() => {
    setJustPaid(new URLSearchParams(window.location.search).get("checkout") === "done");
  }, []);

  async function go(key: string, run: () => Promise<{ url: string }>, failure: string) {
    setBusy(key);
    setError(null);
    try {
      window.location.href = (await run()).url; // the provider's own page
    } catch (err) {
      setError(err instanceof ApiError ? err.message : failure);
      setBusy(null);
    }
  }

  if (!ready || !session) return null;

  return (
    <AppShell>
      <div className="space-y-6 animate-fade-in pb-12">
        <div>
          <div className="mb-1 flex items-center gap-2 text-xs font-mono text-teal-400"><CreditCard className="h-3.5 w-3.5" /><span>BILLING</span></div>
          <h1 className="text-2xl font-extrabold tracking-tight text-white lg:text-3xl">Plan and billing</h1>
          <p className="text-xs text-white/50">Plans are priced by the number of products you track.</p>
        </div>

        {justPaid && <GlassCard className="p-4 text-sm text-teal-100">Thanks, your payment went through. Your new plan can take a minute to show here.</GlassCard>}
        {error && <GlassCard className="p-4 text-sm text-rose-300">{error}</GlassCard>}

        {!billing ? <div className="h-40 animate-pulse rounded-2xl bg-white/[0.04]" /> : (
          <>
            <StatusNotice billing={billing} />
            <GlassCard className="space-y-4 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-xs text-white/50">Your plan</p>
                  <p className="text-lg font-bold text-white">{billing.plan_name}</p>
                  {billing.current_period_end && PAYING.has(billing.billing_status) && (
                    <p className="text-xs text-white/45">Renews on {day(billing.current_period_end)}</p>
                  )}
                </div>
                {isAdmin && billing.can_manage && (
                  <button type="button" disabled={busy !== null} onClick={() => go("portal", () => openBillingPortal(session.accessToken), "Could not open the subscription page.")}
                    className="inline-flex items-center gap-2 rounded-lg border border-white/15 px-4 py-2 text-sm text-white/80 hover:text-white disabled:opacity-50">
                    {busy === "portal" && <Loader2 className="h-4 w-4 animate-spin" />} Manage subscription
                  </button>
                )}
              </div>
              <div className="grid gap-4 sm:grid-cols-3">
                <UsageBar label="Products tracked" usage={billing.products} />
                <UsageBar label="Prices followed" usage={billing.price_tracked} />
                <UsageBar label="Users and open invites" usage={billing.users} />
              </div>
            </GlassCard>
            <div className="grid gap-4 md:grid-cols-3">
              {billing.plans.map((plan) => (
                <PlanCard key={plan.key} plan={plan} billing={billing} canBuy={isAdmin} busy={busy === plan.key}
                  onChoose={() => go(plan.key, () => startCheckout(session.accessToken, plan.key), "Could not start the payment.")} />
              ))}
            </div>
          </>
        )}
      </div>
    </AppShell>
  );
}
