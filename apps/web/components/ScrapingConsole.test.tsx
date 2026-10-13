import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ScrapeJob, ScrapeResults, ScrapeStatus } from "@/lib/scraping";

vi.mock("@/lib/scraping", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/scraping")>();
  return {
    ...actual,
    getScrapeStatus: vi.fn(), listScrapeJobs: vi.fn(), createScrapeJob: vi.fn(), uploadScrapeJob: vi.fn(),
    getScrapeResults: vi.fn(), cancelScrapeJob: vi.fn(), deleteScrapeJob: vi.fn(), downloadScrapeCsv: vi.fn(),
  };
});

import { ApiError } from "@/lib/api";
import {
  cancelScrapeJob, createScrapeJob, deleteScrapeJob, downloadScrapeCsv, getScrapeResults, getScrapeStatus, listScrapeJobs, uploadScrapeJob,
} from "@/lib/scraping";
import { ScrapingConsole } from "@/components/ScrapingConsole";

const status = vi.mocked(getScrapeStatus);
const list = vi.mocked(listScrapeJobs);
const create = vi.mocked(createScrapeJob);
const upload = vi.mocked(uploadScrapeJob);
const results = vi.mocked(getScrapeResults);
const cancel = vi.mocked(cancelScrapeJob);
const remove = vi.mocked(deleteScrapeJob);
const csv = vi.mocked(downloadScrapeCsv);

const state = (over: Partial<ScrapeStatus> = {}): ScrapeStatus => ({
  reachable: true, queued: 3, running: 1, proxies: { configured: 4, ready: 3, require_proxy: false, strategy: "round_robin" }, ...over,
});
const job = (over: Partial<ScrapeJob> = {}): ScrapeJob => ({
  id: "0123456789abcdef0123456789abcdef", name: "Dog beds", status: "completed", total: 4,
  counts: { queued: 0, running: 0, done: 3, failed: 1, cancelled: 0 }, created_at: new Date().toISOString(), started_at: null, finished_at: null,
  error: null, target: { selectors: { name: "a::text" } }, options: {}, skipped: 0, ...over,
});
const found = (over: Partial<ScrapeResults> = {}): ScrapeResults => ({
  job_id: "x", total: 2, items: [
    { keyword: "dog bed", url: null, status: "done", http_status: 200, error: null, proxy: null, rows: [{ name: "Orthopedic dog bed", price: "$19.99" }, { name: "Cooling dog bed", price: "$24.50" }] },
    { keyword: "cat toy", url: null, status: "failed", http_status: 404, error: "HTTP 404", proxy: null, rows: [] },
  ], ...over,
});

const fill = (name: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } });

beforeEach(() => {
  status.mockResolvedValue(state());
  list.mockResolvedValue([job()]);
  results.mockResolvedValue(found());
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.useRealTimers();
});

async function setUpAndFill(extra: () => void = () => {}) {
  render(<ScrapingConsole token="t" />);
  await screen.findByText("Dog beds");
  fill("Address for each keyword", "https://shop.example/search?q={keyword}");
  fill("Keywords or addresses, one per line", "dog bed\n  cat toy \nhttps://shop.example/p/9\n");
  fill("Field 1 name", "name");
  fill("Field 1 CSS selector", "a.name::text");
  extra();
}

describe("ScrapingConsole", () => {
  it("shows the engine's state, how many proxies are ready, and each job with its progress", async () => {
    render(<ScrapingConsole token="t" />);
    expect(await screen.findByText("Dog beds")).toBeTruthy();
    const bar = within(screen.getByLabelText("Engine status"));
    expect(bar.getByText("engine running")).toBeTruthy();
    expect(bar.getByText(/waiting/).textContent).toContain("3 waiting");
    expect(bar.getByText(/proxies ready/).textContent).toContain("3 of 4 proxies ready");
    expect(screen.getByText(/3 done, 1 failed of 4/)).toBeTruthy();
    expect(screen.getByRole("progressbar", { name: "Job progress" }).getAttribute("aria-valuenow")).toBe("100");
  });

  it("warns when there are no proxies, and says what that means", async () => {
    status.mockResolvedValue(state({ proxies: { configured: 0, ready: 0, require_proxy: true, strategy: "round_robin" } }));
    render(<ScrapingConsole token="t" />);
    expect(await screen.findByText(/nothing can be fetched without a proxy/)).toBeTruthy();
    cleanup();
    status.mockResolvedValue(state({ proxies: { configured: 0, ready: 0, require_proxy: false, strategy: "round_robin" } }));
    render(<ScrapingConsole token="t" />);
    expect(await screen.findByText(/fetching from the server's own address/)).toBeTruthy();
  });

  it("sends keywords and addresses told apart, the fields as typed, and the options, then opens the new job's results", async () => {
    create.mockResolvedValue(job({ id: "f".repeat(32), name: "beds" }));
    await setUpAndFill(() => {
      fill("Name (optional)", "beds");
      fill(/Row selector/, ".item");
      fireEvent.click(screen.getByRole("button", { name: "Add field" }));
      fill("Field 2 name", "tags");
      fill("Field 2 CSS selector", ".tag::text");
      fireEvent.click(within(screen.getByLabelText("New scraping job")).getAllByLabelText("all matches")[1]);
      fill("Pause between pages (s)", "3");
      fill("Attempts", "2");
    });
    fireEvent.click(screen.getByRole("button", { name: "Start job" }));
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create).toHaveBeenCalledWith("t", {
      name: "beds",
      keywords: ["dog bed", "cat toy"],
      urls: ["https://shop.example/p/9"],
      target: { selectors: { name: "a.name::text", tags: { css: ".tag::text", all: true } }, url_template: "https://shop.example/search?q={keyword}", row_selector: ".item" },
      options: { use_proxy: true, delay_seconds: 3, max_attempts: 2 },
    });
    await waitFor(() => expect(results).toHaveBeenCalledWith("t", "f".repeat(32)));
    expect(await screen.findByText("Orthopedic dog bed")).toBeTruthy();
    expect((screen.getByLabelText("Keywords or addresses, one per line") as HTMLTextAreaElement).value).toBe("");
  });

  it("can leave the proxy pool out for one job", async () => {
    create.mockResolvedValue(job());
    await setUpAndFill();
    fireEvent.click(screen.getByLabelText("Use the proxy pool"));
    fireEvent.click(screen.getByRole("button", { name: "Start job" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][1].options).toEqual({ use_proxy: false });
  });

  it.each([
    ["keywords with no address template", () => fill("Address for each keyword", ""), /need an address template with \{keyword\}/],
    ["a template without {keyword}", () => fill("Address for each keyword", "https://shop.example/search"), /need an address template with \{keyword\}/],
    ["no keywords", () => fill("Keywords or addresses, one per line", "  \n"), /at least one keyword or address/],
    ["a field name that cannot be used", () => fill("Field 1 name", "1bad"), /Field name "1bad"/],
    ["a field with no selector", () => fill("Field 1 CSS selector", ""), /Give the field "name" a CSS selector/],
    ["no field at all", () => { fill("Field 1 name", ""); fill("Field 1 CSS selector", ""); }, /at least one field to keep/],
  ])("does not start a job with %s", async (_why, change, message) => {
    await setUpAndFill(change);
    fireEvent.click(screen.getByRole("button", { name: "Start job" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(message);
    expect(create).not.toHaveBeenCalled();
  });

  it("does not start a job with a field name used twice", async () => {
    await setUpAndFill(() => {
      fireEvent.click(screen.getByRole("button", { name: "Add field" }));
      fill("Field 2 name", " name ");
      fill("Field 2 CSS selector", ".other::text");
    });
    fireEvent.click(screen.getByRole("button", { name: "Start job" }));
    expect((await screen.findByRole("alert")).textContent).toContain('"name" is used twice');
    expect(create).not.toHaveBeenCalled();
  });

  it("addresses alone need no template", async () => {
    create.mockResolvedValue(job());
    await setUpAndFill(() => {
      fill("Address for each keyword", "");
      fill("Keywords or addresses, one per line", "https://shop.example/p/1\nhttps://shop.example/p/2");
    });
    fireEvent.click(screen.getByRole("button", { name: "Start job" }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][1]).toMatchObject({ keywords: [], urls: ["https://shop.example/p/1", "https://shop.example/p/2"] });
  });

  it("uploads a bulk file with the job's target and options but no keywords, and asks for a file first", async () => {
    upload.mockResolvedValue(job());
    render(<ScrapingConsole token="t" />);
    await screen.findByText("Dog beds");
    fireEvent.click(screen.getByRole("tab", { name: "Bulk file" }));
    expect(screen.queryByLabelText("Keywords or addresses, one per line")).toBeNull();
    fill("Name (optional)", "beds file");
    fill("Address for each keyword", "https://shop.example/search?q={keyword}");
    fill("Field 1 name", "name");
    fill("Field 1 CSS selector", "a.name::text");
    fireEvent.click(screen.getByRole("button", { name: "Start job" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Choose a \.txt, \.csv/);
    expect(upload).not.toHaveBeenCalled();
    const file = new File(["keyword\ndog bed\n"], "beds.csv", { type: "text/csv" });
    fireEvent.change(screen.getByLabelText(/^File \(/), { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Start job" }));
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    expect(upload).toHaveBeenCalledWith("t", file, { name: "beds file", target: { selectors: { name: "a.name::text" }, url_template: "https://shop.example/search?q={keyword}" }, options: { use_proxy: true } });
  });

  it("shows the service's reason when it refuses a job, and keeps what was typed", async () => {
    create.mockRejectedValue(new ApiError(422, "http://10.0.0.5/: 10.0.0.5 is not a public address"));
    await setUpAndFill();
    fireEvent.click(screen.getByRole("button", { name: "Start job" }));
    expect((await screen.findByRole("alert")).textContent).toContain("not a public address");
    expect((screen.getByLabelText("Keywords or addresses, one per line") as HTMLTextAreaElement).value).toContain("dog bed");
  });

  it("says plainly when the engine cannot be reached", async () => {
    status.mockRejectedValue(new ApiError(502, "The scraping engine is not reachable."));
    list.mockRejectedValue(new ApiError(502, "The scraping engine is not reachable."));
    render(<ScrapingConsole token="t" />);
    expect((await screen.findByRole("alert")).textContent).toContain("not reachable");
    expect(screen.queryByLabelText("Engine status")).toBeNull();
    expect(await screen.findByText(/No jobs yet/)).toBeTruthy();
  });

  it("cancels a running job with one click, but deleting a finished one asks twice", async () => {
    list.mockResolvedValue([job({ id: "a".repeat(32), name: "Live", status: "running" }), job({ id: "b".repeat(32), name: "Done" })]);
    cancel.mockResolvedValue(job());
    remove.mockResolvedValue(undefined);
    render(<ScrapingConsole token="t" />);
    await screen.findByText("Live");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(cancel).toHaveBeenCalledWith("t", "a".repeat(32)));
    fireEvent.click(screen.getByRole("button", { name: "Delete Done" }));
    expect(remove).not.toHaveBeenCalled(); // the first click only asks
    fireEvent.click(screen.getByRole("button", { name: "Keep" }));
    expect(screen.getByRole("button", { name: "Delete Done" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Delete Done" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("t", "b".repeat(32)));
  });

  it("closes the results of a job that was just deleted, and leaves another job's results open", async () => {
    list.mockResolvedValue([job({ id: "a".repeat(32), name: "One" }), job({ id: "b".repeat(32), name: "Two" })]);
    remove.mockResolvedValue(undefined);
    render(<ScrapingConsole token="t" />);
    await screen.findByText("One");
    fireEvent.click(screen.getAllByRole("button", { name: "Results" })[0]);
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Delete Two" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("t", "b".repeat(32)));
    expect(screen.getByRole("table")).toBeTruthy(); // job One's results stay
    fireEvent.click(screen.getByRole("button", { name: "Delete One" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("t", "a".repeat(32)));
    await waitFor(() => expect(screen.queryByRole("table")).toBeNull());
  });

  it("shows a note on a page that was fetched but gave no rows", async () => {
    results.mockResolvedValue(found({ total: 1, items: [{ keyword: "empty", url: null, status: "done", http_status: 200, error: "the page was fetched but no rows matched the selectors", proxy: null, rows: [] }] }));
    render(<ScrapingConsole token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: "Results" }));
    const note = await screen.findByText(/no rows matched the selectors/);
    expect(note.className).toContain("rose");
  });

  it("shows each row a page gave, the reason a keyword failed, and how much more there is", async () => {
    results.mockResolvedValue(found({ total: 500 }));
    render(<ScrapingConsole token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: "Results" }));
    const table = within(await screen.findByRole("table"));
    expect(table.getByText("Orthopedic dog bed")).toBeTruthy();
    expect(table.getByText("$24.50")).toBeTruthy();
    expect(table.getByText("2 rows")).toBeTruthy();
    expect(table.getByText("HTTP 404").className).toContain("rose");
    expect(table.getByRole("columnheader", { name: "price" })).toBeTruthy();
    expect(screen.getByText(/Showing the first 2 of 500/)).toBeTruthy();
  });

  it("downloads the full results as a CSV file", async () => {
    csv.mockResolvedValue(new Blob(["keyword\n"], { type: "text/csv" }));
    const create_ = vi.fn(() => "blob:x");
    Object.assign(URL, { createObjectURL: create_, revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<ScrapingConsole token="t" />);
    fireEvent.click(await screen.findByRole("button", { name: /Download CSV of Dog beds/ }));
    await waitFor(() => expect(csv).toHaveBeenCalledWith("t", "0123456789abcdef0123456789abcdef"));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(create_).toHaveBeenCalled();
    click.mockRestore();
  });

  it("keeps refreshing while a job is running and stops once nothing is", async () => {
    vi.useFakeTimers();
    list.mockResolvedValue([job({ status: "running" })]);
    render(<ScrapingConsole token="t" />);
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(list).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Results" }));
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    const opened = results.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(3100); });
    expect(list).toHaveBeenCalledTimes(2);
    expect(results.mock.calls.length).toBeGreaterThan(opened); // the open results follow the job
    list.mockResolvedValue([job({ status: "completed" })]);
    await act(async () => { await vi.advanceTimersByTimeAsync(3100); });
    expect(list).toHaveBeenCalledTimes(3);
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(list).toHaveBeenCalledTimes(3); // nothing active: no more polling
  });
});

describe("presets: nobody writes selectors", () => {
  const pick = (name: RegExp) => fireEvent.click(screen.getByRole("radio", { name }));
  const start = () => fireEvent.click(screen.getByRole("button", { name: "Start job" }));
  const AMAZON_ROWS = 'div[data-component-type="s-search-result"]';

  async function open() {
    render(<ScrapingConsole token="t" />);
    await screen.findByText("Dog beds");
  }

  it("offers the ready-made pages and 'Something else', with 'Something else' chosen to begin with", async () => {
    await open();
    const group = within(screen.getByRole("radiogroup", { name: "What are you reading?" }));
    expect(group.getAllByRole("radio").map((r) => r.textContent)).toEqual([
      "Amazon search resultsA list of products", "Amazon product pageOne product", "Walmart productsPaid · search words or search pages",
      "Target productsPaid · search, category or product pages", "Something elseI write the selectors myself"]);
    expect(group.getByRole("radio", { name: /Something else/ }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByLabelText("Field 1 CSS selector")).toBeTruthy(); // the old form is still there
  });

  it("a preset swaps the selector boxes for what it keeps, and fills in the pause", async () => {
    await open();
    pick(/Amazon search results/);
    expect(screen.queryByLabelText("Field 1 CSS selector")).toBeNull();
    expect(screen.queryByLabelText("Address for each keyword")).toBeNull();
    const kept = within(screen.getByLabelText("What this keeps"));
    for (const field of ["asin", "title", "price", "rating", "reviews", "image"]) expect(kept.getByText(field)).toBeTruthy();
    expect((screen.getByLabelText("Pause between pages (s)") as HTMLInputElement).value).toBe("5");
  });

  it("sends a file of addresses with the preset's selectors and its name, and no selector was typed", async () => {
    upload.mockResolvedValue(job({ id: "a".repeat(32) }));
    await open();
    fireEvent.click(screen.getByRole("tab", { name: "Bulk file" }));
    pick(/Amazon search results/);
    fireEvent.change(screen.getByLabelText(/^File/), { target: { files: [new File(["url\nhttps://www.amazon.com/s?k=oats\n"], "urls.csv", { type: "text/csv" })] } });
    start();
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    const [, , spec] = upload.mock.calls[0];
    expect(spec).toEqual({
      name: "Amazon search results",
      target: {
        url_template: "https://www.amazon.com/s?k={keyword}", row_selector: AMAZON_ROWS,
        selectors: {
          asin: "::attr(data-asin)", title: "h2 span::text", price: ".a-price .a-offscreen::text", rating: ".a-icon-alt::text",
          reviews: "a[href*='customerReviews'] span::text", image: "img.s-image::attr(src)",
        },
      },
      options: { use_proxy: true, delay_seconds: 5 },
    });
  });

  it("searches keywords on amazon.com with the preset's address, and a name typed by the person wins", async () => {
    create.mockResolvedValue(job({ id: "b".repeat(32) }));
    await open();
    pick(/Amazon search results/);
    fill("Name (optional)", "Oats this week");
    fill("Keywords or addresses, one per line", "oatmeal\nprotein bar");
    start();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    const sent = create.mock.calls[0][1];
    expect(sent.name).toBe("Oats this week");
    expect(sent.keywords).toEqual(["oatmeal", "protein bar"]);
    expect(sent.target.url_template).toBe("https://www.amazon.com/s?k={keyword}");
    expect(sent.target.row_selector).toBe(AMAZON_ROWS);
  });

  it("the product-page preset reads addresses, not keywords, and says so", async () => {
    await open();
    pick(/Amazon product page/);
    fill("Keywords or addresses, one per line", "oatmeal");
    start();
    expect((await screen.findByRole("alert")).textContent).toContain("pages you already have the address of");
    expect(create).not.toHaveBeenCalled();
    fill("Keywords or addresses, one per line", "https://www.amazon.com/dp/B094TG5HDJ");
    create.mockResolvedValue(job({ id: "c".repeat(32) }));
    start();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][1]).toMatchObject({
      name: "Amazon product page", keywords: [], urls: ["https://www.amazon.com/dp/B094TG5HDJ"],
      target: { selectors: { title: "#productTitle::text", price: "#corePrice_feature_div .a-offscreen::text", rating: "#acrPopover .a-icon-alt::text", rating_count: "#acrCustomerReviewText::text" } },
    });
  });

  it("'Edit the selectors' turns the preset into editable fields, and what is changed is what is sent", async () => {
    create.mockResolvedValue(job({ id: "d".repeat(32) }));
    await open();
    pick(/Amazon search results/);
    fireEvent.click(screen.getByRole("button", { name: "Edit the selectors" }));
    expect((screen.getByLabelText(/Row selector/) as HTMLInputElement).value).toBe(AMAZON_ROWS);
    expect((screen.getByLabelText("Address for each keyword") as HTMLInputElement).value).toBe("https://www.amazon.com/s?k={keyword}");
    expect((screen.getByLabelText("Field 2 name") as HTMLInputElement).value).toBe("title");
    expect((screen.getByLabelText("Field 2 CSS selector") as HTMLInputElement).value).toBe("h2 span::text");
    expect(screen.getByRole("radio", { name: /Something else/ }).getAttribute("aria-checked")).toBe("true");
    fill("Field 2 CSS selector", "h2 a span::text");
    fill("Keywords or addresses, one per line", "oatmeal");
    start();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    const { target, name } = create.mock.calls[0][1];
    expect(target.selectors?.title).toBe("h2 a span::text");
    expect(Object.keys(target.selectors ?? {})).toEqual(["asin", "title", "price", "rating", "reviews", "image"]);
    expect(name).toBeUndefined(); // a custom job keeps its own (empty) name
  });

  it("a paid source says what it costs, keeps a fixed set of columns and offers no selectors, proxy or pauses to set", async () => {
    await open();
    pick(/Walmart products/);
    const kept = within(screen.getByLabelText("What this keeps"));
    for (const column of ["name", "price", "was_price", "on_sale", "seller"]) expect(kept.getByText(column)).toBeTruthy();
    expect(kept.getByText(/Paid, through Apify: about 20 cents for a page of 40 products/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit the selectors" })).toBeNull();
    for (const gone of ["Use the proxy pool", "Pause between pages (s)", "Attempts", "Address for each keyword"]) expect(screen.queryByLabelText(gone)).toBeNull();
    pick(/Target products/);
    expect(within(screen.getByLabelText("What this keeps")).getByText(/about 9 cents for 50 products/)).toBeTruthy();
    pick(/Amazon search results/); // and the controls come back for a page that is fetched here
    expect(screen.getByLabelText("Pause between pages (s)")).toBeTruthy();
    expect((screen.getByLabelText("Pause between pages (s)") as HTMLInputElement).value).toBe("5");
  });

  it("Walmart keywords go as a paid job with the source and nothing to fetch with: no selectors, no address, no options", async () => {
    create.mockResolvedValue(job({ id: "e".repeat(32) }));
    await open();
    pick(/Walmart products/);
    fill("Keywords or addresses, one per line", "candy\nhttps://www.walmart.com/search?q=dog+bed");
    start();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(create.mock.calls[0][1]).toEqual({ name: "Walmart products", keywords: ["candy"], urls: ["https://www.walmart.com/search?q=dog+bed"], target: { source: "walmart" }, options: {} });
  });

  it("a file goes to a paid source the same way, and an earlier pause or attempts count is not carried over", async () => {
    upload.mockResolvedValue(job({ id: "f".repeat(32) }));
    await open();
    fireEvent.click(screen.getByRole("tab", { name: "Bulk file" }));
    pick(/Amazon search results/);
    fill("Attempts", "4"); // typed for a fetched job...
    pick(/Target products/); // ...then the person chooses a paid one
    fireEvent.change(screen.getByLabelText(/^File/), { target: { files: [new File(["url\nhttps://www.target.com/p/x/-/A-1\n"], "t.csv", { type: "text/csv" })] } });
    start();
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    expect(upload.mock.calls[0][2]).toEqual({ name: "Target products", target: { source: "target" }, options: {} });
  });

  it("shows what a paid job cost, in cents when it is small, and nothing for a job fetched here", async () => {
    list.mockResolvedValue([job({ id: "1".repeat(32), name: "Walmart run", cost_usd: 0.0204 }), job({ id: "2".repeat(32), name: "Big run", cost_usd: 1.2349 }),
      job({ id: "3".repeat(32), name: "Free run", cost_usd: 0 })]);
    render(<ScrapingConsole token="t" />);
    await screen.findByText("Walmart run");
    expect(screen.getByText(/cost about \$0\.020/)).toBeTruthy();
    expect(screen.getByText(/cost about \$1\.23/)).toBeTruthy();
    expect(screen.getAllByText(/cost about/)).toHaveLength(2);
  });

  it("a message about the last choice goes away when another is chosen", async () => {
    await open();
    pick(/Amazon product page/);
    fill("Keywords or addresses, one per line", "oatmeal");
    start();
    expect((await screen.findByRole("alert")).textContent).toContain("pages you already have the address of");
    pick(/Amazon search results/);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("going back to 'Something else' brings the boxes back and a custom job is checked as before", async () => {
    await open();
    pick(/Amazon search results/);
    pick(/Something else/);
    expect(screen.getByLabelText("Field 1 CSS selector")).toBeTruthy();
    fill("Keywords or addresses, one per line", "dog bed");
    start();
    expect((await screen.findByRole("alert")).textContent).toContain("Add at least one field");
  });
});
