import { redirect } from "next/navigation";

// Keywords now sit at the bottom of the Search page (docs/UX_SIMPLIFICATION_PLAN.md); old links land there.
export default function KeywordsPage() {
  redirect("/trends#keywords");
}
