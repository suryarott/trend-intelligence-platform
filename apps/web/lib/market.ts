/** The one market this deployment serves: NEXT_PUBLIC_MARKET, set to the same value as the API's and engines' MARKET (US or IN).
 * The home market's data comes from the collectors; other countries only from on-demand research. */
const MARKETS = {
  US: { code: "US", country: "United States", amazon: "Amazon US", currency: "USD" },
  IN: { code: "IN", country: "India", amazon: "Amazon India", currency: "INR" },
} as const;

export const MARKET = MARKETS[process.env.NEXT_PUBLIC_MARKET === "IN" ? "IN" : "US"];
