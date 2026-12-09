import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as api from "@/lib/api";
import { MyEmailChoice } from "@/components/MyEmailChoice";

afterEach(() => vi.restoreAllMocks());

describe("MyEmailChoice", () => {
  it("shows the user's own choice and saves only that field", async () => {
    vi.spyOn(api, "getMyEmailChoices").mockResolvedValue({ email_alerts: true, email_reports: true });
    const save = vi.spyOn(api, "setMyEmailChoices").mockResolvedValue({ email_alerts: false, email_reports: true });
    render(<MyEmailChoice token="t" field="email_alerts" label="Email me alerts" />);
    const box = await screen.findByRole("checkbox", { name: /Email me alerts/ });
    expect((box as HTMLInputElement).checked).toBe(true);
    fireEvent.click(box);
    await waitFor(() => expect(save).toHaveBeenCalledWith("t", { email_alerts: false }));
    expect((box as HTMLInputElement).checked).toBe(false);
  });

  it("puts the box back and says so when saving fails", async () => {
    vi.spyOn(api, "getMyEmailChoices").mockResolvedValue({ email_alerts: true, email_reports: false });
    vi.spyOn(api, "setMyEmailChoices").mockRejectedValue(new Error("down"));
    render(<MyEmailChoice token="t" field="email_reports" label="Email me the report" />);
    const box = await screen.findByRole("checkbox", { name: /Email me the report/ });
    fireEvent.click(box);
    await screen.findByText(/Could not save/);
    expect((box as HTMLInputElement).checked).toBe(false);
  });
});
