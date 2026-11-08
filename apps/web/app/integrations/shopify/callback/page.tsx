"use client";

import React, { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { AlertCircle, CheckCircle2, Loader2 } from "lucide-react";
import { ApiError, completeShopifyInstall } from "@/lib/api";
import { getSession } from "@/lib/session";

/** Shopify sends the merchant back here after they approve our app. The
 * query string (code, shop, state, hmac, …) is passed to the API with the
 * user's own session, which checks Shopify's signature and that this same
 * user started the install for this same organization and store. */
export default function ShopifyCallbackPage() {
  const router = useRouter();
  const [state, setState] = useState<"working" | "done" | "error">("working");
  const [message, setMessage] = useState("Connecting your store…");
  const sent = useRef(false);

  useEffect(() => {
    if (sent.current) return;
    sent.current = true;
    const session = getSession();
    if (!session) {
      setState("error");
      setMessage("You're signed out. Sign in, then connect Shopify again from Sales Data.");
      return;
    }
    const params = Object.fromEntries(new URLSearchParams(window.location.search).entries());
    completeShopifyInstall(session.accessToken, params)
      .then((result) => {
        setState("done");
        setMessage(`Connected ${result.shop_domain}. Importing your orders now…`);
        setTimeout(() => router.replace("/sales"), 1800);
      })
      .catch((err) => {
        setState("error");
        setMessage(err instanceof ApiError ? err.message : "Couldn't finish connecting Shopify.");
      });
  }, [router]);

  return (
    <div className="min-h-screen bg-surface-base text-white flex items-center justify-center p-4">
      <div className="max-w-md w-full rounded-2xl border border-white/[0.1] bg-white/[0.03] p-8 text-center space-y-4">
        {state === "working" && <Loader2 className="h-8 w-8 mx-auto animate-spin text-teal-400" />}
        {state === "done" && <CheckCircle2 className="h-8 w-8 mx-auto text-emerald-400" />}
        {state === "error" && <AlertCircle className="h-8 w-8 mx-auto text-rose-400" />}
        <p className="text-sm text-white/80">{message}</p>
        {state === "error" && (
          <button
            onClick={() => router.replace("/sales")}
            className="rounded-xl bg-white/[0.06] px-4 py-2 text-xs text-white hover:bg-white/[0.1]"
          >
            Back to Sales Data
          </button>
        )}
      </div>
    </div>
  );
}
