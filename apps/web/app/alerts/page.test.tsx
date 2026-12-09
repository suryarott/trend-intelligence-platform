import type React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/alerts" }));
vi.mock("next/link", () => ({ default: ({ href, children }: { href: string; children: React.ReactNode }) => <a href={href}>{children}</a> }));
vi.mock("@/components/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
// One session object, as the real hook keeps it in state. A new object on every render re-ran the page's load effect (it depends
// on the session) on every keystroke: 36 typed characters meant 36 refetches and re-renders, and under load the first test ran
// past its 5-second limit.
const auth = vi.hoisted(() => ({ session: { accessToken: "tok", organizationId: "o", role: "client_admin" }, ready: true }));
vi.mock("@/lib/session", () => ({ useRequireSession: () => auth }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual, listAlertRules: vi.fn(), listAlertHistory: vi.fn(), createAlertRule: vi.fn(), updateAlertRule: vi.fn(), deleteAlertRule: vi.fn(),
    getMyEmailChoices: vi.fn().mockResolvedValue({ email_alerts: true, email_reports: true }),
  };
});

import { createAlertRule, listAlertHistory, listAlertRules, type AlertRule } from "@/lib/api";
import AlertsPage from "@/app/alerts/page";

const create = vi.mocked(createAlertRule);

const saved = (over: Partial<AlertRule>): AlertRule => ({ id: "r1", name: "Saved", rule_json: {}, channel: "webhook", webhook_url: "https://hooks.example.com/x", active: true, created_at: "2026-10-06T00:00:00Z", ...over });

beforeEach(() => {
  vi.mocked(listAlertRules).mockResolvedValue([]);
  vi.mocked(listAlertHistory).mockResolvedValue([]);
  create.mockImplementation(async (_t, body) => saved({ id: "new", name: body.name, rule_json: body.rule_json, channel: body.channel, webhook_url: body.webhook_url ?? null }));
});
afterEach(() => vi.clearAllMocks());

async function openForm() {
  render(<AlertsPage />);
  await userEvent.click(await screen.findByRole("button", { name: /Create Alert Rule/ }));
  await userEvent.type(screen.getByPlaceholderText("e.g. Breakthrough Trend Alert"), "My rule");
  await userEvent.type(screen.getByPlaceholderText("https://hooks.example.com/..."), "https://hooks.example.com/abc");
}

describe("creating an alert rule", () => {
  it("saves a trend-score rule in the shape the API evaluator reads, not the old shape that could never fire", async () => {
    await openForm();
    await userEvent.click(screen.getByRole("button", { name: "Save Rule" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    const body = create.mock.calls[0][1];
    expect(body.rule_json).toEqual({ metric: "opportunity", operator: ">=", threshold: 70 });
    expect(body.rule_json).not.toHaveProperty("min_opportunity");
    expect(body.webhook_url).toBe("https://hooks.example.com/abc");
    expect(listAlertRules).toHaveBeenCalledTimes(1); // typing does not reload the page
  });

  it("includes the category only when one is typed", async () => {
    await openForm();
    await userEvent.type(screen.getByPlaceholderText("e.g. wellness, apparel"), "wellness");
    await userEvent.click(screen.getByRole("button", { name: "Save Rule" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][1].rule_json).toEqual({ metric: "opportunity", operator: ">=", threshold: 70, category: "wellness" });
  });

  it("lets a client opt in to demand-signal alerts, which need no score or category", async () => {
    await openForm();
    await userEvent.selectOptions(screen.getByLabelText("Alert me when"), "demand_event");
    expect(screen.queryByPlaceholderText("e.g. wellness, apparel")).toBeNull();
    expect(screen.queryByText(/Minimum Opportunity Score/)).toBeNull();
    expect(screen.getByText(/also appear on your Buy List and product pages/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Save Rule" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][1].rule_json).toEqual({ metric: "demand_event" });
  });

  it("describes each saved rule in plain words instead of showing raw JSON", async () => {
    vi.mocked(listAlertRules).mockResolvedValue([
      saved({ id: "a", name: "Hot trends", rule_json: { metric: "opportunity", operator: ">=", threshold: 80, category: "pets" } }),
      saved({ id: "b", name: "Product surges", rule_json: { metric: "demand_event" } }),
      saved({ id: "c", name: "Made before the fix", rule_json: { min_opportunity: 65 } }),
    ]);
    render(<AlertsPage />);
    expect(await screen.findByText("A trend in pets has an opportunity score of at least 80")).toBeTruthy();
    expect(screen.getByText(/A product of mine has a demand signal/)).toBeTruthy();
    expect(screen.getByText("A trend has an opportunity score of at least 65")).toBeTruthy();
    expect(screen.queryByText(/"metric"/)).toBeNull();
  });
});
