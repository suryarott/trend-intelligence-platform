"use client";

import React from "react";

/** A stored report is a small HTML document written by our own job (app/tasks/reports.py), with publisher text escaped. It is still shown inside
 *  a sandboxed frame with no scripts, so whatever it contained could not run or reach the app; links open in a new tab. */
export function ReportView({ html, title = "Report" }: { html: string; title?: string }) {
  const doc =
    '<!doctype html><html><head><meta charset="utf-8"><base target="_blank">' +
    "<style>body{font:14px/1.5 system-ui,sans-serif;color:#1f2933;background:#fff;margin:16px}h1{font-size:20px}h2{font-size:16px;margin-top:20px}" +
    "a{color:#0f766e}table{border-collapse:collapse}td,th{padding:4px 8px}small{color:#52606d}</style></head><body>" +
    html +
    "</body></html>";
  return (
    <iframe
      title={title}
      srcDoc={doc}
      sandbox="allow-popups allow-popups-to-escape-sandbox"
      className="w-full h-[28rem] rounded-2xl border border-white/[0.06] bg-white"
    />
  );
}
