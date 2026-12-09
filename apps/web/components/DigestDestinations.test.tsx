import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { DigestDestination } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listDigestDestinations: vi.fn(), addDigestDestination: vi.fn(), removeDigestDestination: vi.fn(), testDigestDestination: vi.fn() };
});

import { ApiError, addDigestDestination, listDigestDestinations, removeDigestDestination, testDigestDestination } from "@/lib/api";
import { DigestDestinations } from "@/components/DigestDestinations";

const list = vi.mocked(listDigestDestinations);
const add = vi.mocked(addDigestDestination);
const remove = vi.mocked(removeDigestDestination);
const sendTest = vi.mocked(testDigestDestination);
const slack: DigestDestination = { id: "d1", kind: "slack", hint: "hooks.slack.com/…WXYZ", created_at: "2026-11-22T00:00:00Z", mine: false };
const myPhone: DigestDestination = { id: "w1", kind: "whatsapp", hint: "+91 ••••••3210", created_at: "2026-12-09T00:00:00Z", mine: true };

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("DigestDestinations", () => {
  it("offers Slack and WhatsApp in every market", async () => {
    list.mockResolvedValue([]);
    render(<DigestDestinations token="t" role="client_admin" />);
    expect(await screen.findByText("Only email for now.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add Slack" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add WhatsApp" })).toBeTruthy();
  });

  it("adds a Slack webhook and shows only its masked hint", async () => {
    list.mockResolvedValue([]);
    add.mockResolvedValue(slack);
    render(<DigestDestinations token="t" role="client_admin" />);
    fireEvent.change(await screen.findByLabelText("Slack incoming webhook"), { target: { value: " https://hooks.slack.com/services/T/B/abcdWXYZ " } });
    fireEvent.click(screen.getByRole("button", { name: "Add Slack" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("t", { kind: "slack", target: "https://hooks.slack.com/services/T/B/abcdWXYZ" }));
    expect(await screen.findByText("hooks.slack.com/…WXYZ")).toBeTruthy();
    expect((screen.getByLabelText("Slack incoming webhook") as HTMLInputElement).value).toBe("");
  });

  it("shows the server's reason when a number is refused and keeps what was typed", async () => {
    list.mockResolvedValue([]);
    add.mockRejectedValue(new ApiError(422, "Enter the number with its country code, for example +91 98765 43210."));
    render(<DigestDestinations token="t" role="client_admin" />);
    fireEvent.change(await screen.findByLabelText(/WhatsApp number/), { target: { value: "98765 43210" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /I agree/ }));
    fireEvent.click(screen.getByRole("button", { name: "Add WhatsApp" }));
    expect((await screen.findByRole("alert")).textContent).toContain("country code");
    expect((screen.getByLabelText(/WhatsApp number/) as HTMLInputElement).value).toBe("98765 43210");
  });

  it("sends a test and shows the outcome with the channel's reason, and removes a destination", async () => {
    list.mockResolvedValue([slack]);
    sendTest.mockResolvedValue({ kind: "slack", hint: slack.hint, status: "failed", error: "Slack 404: no_service" });
    remove.mockResolvedValue(undefined);
    render(<DigestDestinations token="t" role="client_admin" />);
    fireEvent.click(await screen.findByRole("button", { name: "Send test" }));
    expect(await screen.findByText("Test failed: Slack 404: no_service")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: `Remove Slack ${slack.hint}` }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("t", "d1"));
    expect(await screen.findByText("Only email for now.")).toBeTruthy();
  });

  it("lets a viewer see the Slack channels but not change them, and add their own WhatsApp number", async () => {
    list.mockResolvedValue([slack]);
    render(<DigestDestinations token="t" role="viewer" />);
    expect(await screen.findByText(slack.hint)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send test" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add Slack" })).toBeNull();
    expect(screen.getByRole("button", { name: "Add WhatsApp" })).toBeTruthy();
  });

  it("adds a WhatsApp number only with the user's consent, then lets only them test or remove it", async () => {
    list.mockResolvedValue([]);
    add.mockResolvedValue(myPhone);
    render(<DigestDestinations token="t" role="viewer" />);
    fireEvent.change(await screen.findByLabelText(/Your WhatsApp number/), { target: { value: "+91 98765 43210" } });
    const button = screen.getByRole("button", { name: "Add WhatsApp" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: /I agree/ }));
    fireEvent.click(button);
    await waitFor(() => expect(add).toHaveBeenCalledWith("t", { kind: "whatsapp", target: "+91 98765 43210", consent: true }));
    expect(await screen.findByText("WhatsApp (you)")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send test" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add WhatsApp" })).toBeNull();  // one number per user
  });
});
