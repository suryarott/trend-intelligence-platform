import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AskResponse, AskSource } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, askQuestion: vi.fn(), sendAskFeedback: vi.fn() };
});

import { ApiError, askQuestion, sendAskFeedback } from "@/lib/api";
import { AskPanel } from "@/components/AskPanel";

const ask = vi.mocked(askQuestion);
const feedback = vi.mocked(sendAskFeedback);

const source = (over: Partial<AskSource> = {}): AskSource => ({
  number: 1, id: "c1", source_type: "trend", title: "Protein Powder Supplements", snippet: "Stage: declining",
  url: "/trends/t1", published_at: null, similarity: 0.74, ...over,
});

const response = (over: Partial<AskResponse> = {}): AskResponse => ({
  id: "a1", status: "answered", answer: [{ text: "Protein powder is declining.", sources: [1, 2] }],
  sources: [source(), source({ number: 2, id: "c2", source_type: "news", title: "Milky Mist revenue grows", url: "https://news.example/m" })],
  asks_left: 29, ...over,
});

async function askAbout(question: string) {
  render(<AskPanel token="t" />);
  await userEvent.type(screen.getByRole("textbox", { name: /ask/i }), question);
  await userEvent.click(screen.getByRole("button", { name: /^ask$/i }));
}

afterEach(() => vi.clearAllMocks());

describe("AskPanel", () => {
  it("shows the answer with each sentence's sources as links, and the answers left today", async () => {
    ask.mockResolvedValue(response());
    await askAbout("protein powder");

    expect(ask).toHaveBeenCalledWith("t", "protein powder");
    expect(await screen.findByText("Protein powder is declining.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "1" }).getAttribute("href")).toBe("/trends/t1");
    const news = screen.getByRole("link", { name: "Milky Mist revenue grows" });
    expect(news.getAttribute("href")).toBe("https://news.example/m");
    expect(news.getAttribute("target")).toBe("_blank");
    expect(news.getAttribute("rel")).toContain("noopener");
    expect(screen.getByText(/29 answers left today/)).toBeTruthy();
  });

  it("says when there is not enough data and still lists the nearest sources", async () => {
    ask.mockResolvedValue(response({ status: "not_enough_data", answer: [], sources: [source({ title: "Hair Accessories" })] }));
    await askAbout("air fryer accessories");

    expect(await screen.findByText(/not enough data on this yet/i)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Hair Accessories" })).toBeTruthy();
  });

  it("says when today's answers are used up, with the sources", async () => {
    ask.mockResolvedValue(response({ status: "limit_reached", answer: [], asks_left: 0 }));
    await askAbout("protein powder");

    expect(await screen.findByText(/today's answers are used up/i)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Protein Powder Supplements" })).toBeTruthy();
  });

  it("shows a best-seller list without a link as plain text", async () => {
    ask.mockResolvedValue(response({ sources: [source({ source_type: "bestseller", title: "Amazon best sellers: Kitchen", url: null })] }));
    await askAbout("tumbler");

    expect(await screen.findByText("Amazon best sellers: Kitchen")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Amazon best sellers: Kitchen" })).toBeNull();
  });

  it("sends thumbs up or down once and thanks the client", async () => {
    ask.mockResolvedValue(response());
    feedback.mockResolvedValue(undefined);
    await askAbout("protein powder");

    await userEvent.click(await screen.findByRole("button", { name: /not helpful/i }));

    expect(feedback).toHaveBeenCalledWith("t", "a1", false);
    expect(await screen.findByText(/thanks/i)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /not helpful/i })).toBeNull();
  });

  it("shows the API's own error", async () => {
    ask.mockRejectedValue(new ApiError(429, "Too many requests"));
    await askAbout("protein powder");

    expect(await screen.findByText("Too many requests")).toBeTruthy();
  });
});
