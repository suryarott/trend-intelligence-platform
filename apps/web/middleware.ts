import { clerkMiddleware } from "@clerk/nextjs/server";

// Route protection stays owned by lib/session.ts's useRequireSession
// (our own app-issued JWT, checked client-side against apps/api) — this
// middleware exists only because @clerk/nextjs's hooks/components
// (ClerkProvider, useAuth, <SignIn/>, <SignUp/>) require it present to
// propagate Clerk's own auth state, not to gate any route itself.
export default clerkMiddleware();

export const config = {
  matcher: ["/((?!_next|.*\\..*).*)", "/(api|trpc)(.*)"],
};
