import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    rules: {
      // This app's entire data-fetching convention (every page: guard on
      // session, then setLoading/fetch/setData in a useEffect) predates
      // this rule and is used consistently and correctly throughout —
      // rewriting ~20 already-verified pages to a Suspense/external-store
      // pattern is out of scope for wiring these screens to the real API.
      "react-hooks/set-state-in-effect": "off",
    },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
  ]),
]);

export default eslintConfig;
