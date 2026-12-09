"use client";

import React, { useEffect, useState } from "react";
import { EmailChoices, getMyEmailChoices, setMyEmailChoices } from "@/lib/api";

/** One of the signed-in user's own email choices, as a checkbox: only this user's emails change. */
export function MyEmailChoice({ token, field, label }: { token: string; field: keyof EmailChoices; label: string }) {
  const [on, setOn] = useState<boolean | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    getMyEmailChoices(token).then((c) => setOn(c[field])).catch(() => setError(true));
  }, [token, field]);

  const change = (next: boolean) => {
    setOn(next);
    setError(false);
    setMyEmailChoices(token, { [field]: next })
      .then((c) => setOn(c[field]))
      .catch(() => { setOn(!next); setError(true); });
  };

  if (on === null && !error) return null;
  return (
    <label className="flex items-center gap-2 text-xs text-white/70 cursor-pointer">
      <input type="checkbox" className="accent-teal-400" checked={!!on} disabled={on === null} onChange={(e) => change(e.target.checked)} />
      <span>{label}</span>
      {error && <span className="text-rose-300">Could not save. Try again.</span>}
    </label>
  );
}
