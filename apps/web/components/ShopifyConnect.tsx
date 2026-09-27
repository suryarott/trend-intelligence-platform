"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Loader2, RefreshCw, Store } from "lucide-react";
import { GlassCard } from "@/components/GlassCard";
import { StatusBadge } from "@/components/StatusBadge";
import {
  ApiError,
  ShopifyStatus,
  disconnectShopify,
  getShopifyStatus,
  startShopifyInstall,
  syncShopifyNow,
} from "@/lib/api";

/** Connect the client's own Shopify store (our Shopify app, OAuth). Orders
 * then sync into Sales Data every 6 hours. */
export function ShopifyConnect({ token }: { token: string }) {
  const [info, setInfo] = useState<ShopifyStatus | null>(null);
  const [shop, setShop] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setInfo(await getShopifyStatus(token));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't load Shopify status.");
    }
  }, [token]);

  useEffect(() => {
    load();
  }, [load]);

  async function connect(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { authorize_url } = await startShopifyInstall(token, shop);
      window.location.href = authorize_url; // Shopify asks the merchant to approve, then returns to /integrations/shopify/callback
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't start the Shopify connection.");
      setBusy(false);
    }
  }

  async function run(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await action();
      setMessage(done);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <GlassCard className="p-5 space-y-3">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Store className="h-4 w-4 text-emerald-400" />
          <p className="text-sm font-semibold text-white">Shopify</p>
        </div>
        {info?.connected &&
          (info.status === "active" ? (
            <StatusBadge label="Connected" variant="emerald" />
          ) : info.status === "error" ? (
            <StatusBadge label="Sync failing" variant="rose" />
          ) : null)}
      </div>

      {!info ? (
        <div className="h-10 rounded-xl bg-white/[0.04] animate-pulse" />
      ) : info.connected ? (
        <div className="space-y-2 text-xs">
          <p className="text-white/70">
            <span className="font-mono">{info.shop_domain}</span> · orders sync every 6 hours
            {info.last_synced_at
              ? ` · last synced ${new Date(info.last_synced_at).toLocaleString()}`
              : " · first sync in progress"}
          </p>
          {info.last_error && (
            <p className="flex items-start gap-1.5 text-rose-300">
              <AlertCircle className="h-3.5 w-3.5 mt-0.5 shrink-0" /> {info.last_error}
            </p>
          )}
          <p className="text-white/40">
            Use either Shopify or CSV for the same sales, not both, or those days are counted twice.
          </p>
          <div className="flex gap-2 pt-1">
            <button
              onClick={() => run(() => syncShopifyNow(token), "Sync queued, refresh in a minute.")}
              disabled={busy}
              className="flex items-center gap-1.5 rounded-xl border border-white/[0.1] px-3 py-1.5 text-white/80 hover:text-white disabled:opacity-50"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Sync now
            </button>
            <button
              onClick={() => {
                if (window.confirm("Disconnect this store? Sales already imported are kept.")) {
                  run(() => disconnectShopify(token), "Disconnected.");
                }
              }}
              disabled={busy}
              className="rounded-xl px-3 py-1.5 text-rose-300/80 hover:text-rose-200 disabled:opacity-50"
            >
              Disconnect
            </button>
          </div>
        </div>
      ) : !info.available ? (
        <p className="text-xs text-white/50">
          Shopify connection isn&apos;t set up on this deployment yet (the platform&apos;s Shopify app credentials are
          missing). Upload a sales CSV instead for now.
        </p>
      ) : (
        <form onSubmit={connect} className="space-y-2">
          <p className="text-xs text-white/50">
            Connect your store to import orders automatically. You&apos;ll approve read-only access to orders and
            products in Shopify.
          </p>
          <div className="flex gap-2">
            <input
              value={shop}
              onChange={(e) => setShop(e.target.value)}
              placeholder="your-store.myshopify.com"
              className="flex-1 rounded-xl bg-white/[0.03] border border-white/[0.08] px-3 py-2 text-sm text-white placeholder:text-white/30 focus:outline-none focus:border-emerald-500/50"
            />
            <button
              type="submit"
              disabled={busy || !shop.trim()}
              className="flex items-center gap-2 rounded-xl bg-emerald-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
            >
              {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Connect Shopify
            </button>
          </div>
        </form>
      )}

      {message && (
        <p className="flex items-center gap-1.5 text-xs text-emerald-300">
          <CheckCircle2 className="h-3.5 w-3.5" /> {message}
        </p>
      )}
      {error && <p className="text-xs text-rose-300">{error}</p>}
    </GlassCard>
  );
}
