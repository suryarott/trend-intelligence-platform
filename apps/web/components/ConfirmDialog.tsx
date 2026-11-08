"use client";

import React, { useEffect, useState } from "react";
import { AlertTriangle, Loader2 } from "lucide-react";

/** A warning to confirm before something that cannot be undone. With `typeToConfirm`, the button stays off until that word is typed. */
export function ConfirmDialog({
  open, title, message, confirmLabel, typeToConfirm, busy = false, error, onConfirm, onCancel,
}: {
  open: boolean;
  title: string;
  message: React.ReactNode;
  confirmLabel: string;
  typeToConfirm?: string;
  busy?: boolean;
  error?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const [typed, setTyped] = useState("");
  useEffect(() => {
    if (!open) return;
    setTyped("");
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onCancel();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, busy, onCancel]);
  if (!open) return null;
  const ready = !busy && (!typeToConfirm || typed.trim().toLowerCase() === typeToConfirm.toLowerCase());
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={() => !busy && onCancel()}>
      <div role="alertdialog" aria-modal="true" aria-labelledby="confirm-title" onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md space-y-4 rounded-2xl border border-rose-500/30 bg-surface-raised p-6 shadow-2xl">
        <div className="flex items-start gap-3">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-rose-300" />
          <div className="space-y-2">
            <h2 id="confirm-title" className="text-base font-semibold text-white">{title}</h2>
            <div className="text-sm leading-6 text-white/70">{message}</div>
          </div>
        </div>
        {typeToConfirm && (
          <label className="block space-y-1.5 text-xs text-white/60">
            <span>Type <span className="font-mono text-white">{typeToConfirm}</span> to confirm</span>
            <input autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} disabled={busy}
              className="w-full rounded-lg border border-white/10 bg-white/[0.04] px-3 py-2 text-sm text-white outline-none focus:border-rose-400/50" />
          </label>
        )}
        {error && <p className="text-xs text-rose-300">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onCancel} disabled={busy} className="rounded-lg border border-white/10 px-4 py-2 text-xs text-white/70 hover:text-white disabled:opacity-50">Cancel</button>
          <button type="button" onClick={onConfirm} disabled={!ready}
            className="inline-flex items-center gap-1.5 rounded-lg bg-rose-500/80 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-500 disabled:opacity-40">
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}{confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
