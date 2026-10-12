import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import {
  cancelScrapeJob, createScrapeJob, deleteScrapeJob, downloadScrapeCsv, getScrapeResults, getScrapeStatus, listScrapeJobs, uploadScrapeJob,
} from "@/lib/scraping";

const fetchMock = vi.fn();

function answer(body: unknown, init: { status?: number; type?: string } = {}) {
  const status = init.status ?? 200;
  fetchMock.mockResolvedValueOnce({
    ok: status < 400, status, statusText: "Reason", headers: { get: () => init.type ?? "application/json" },
    json: async () => body, blob: async () => new Blob([String(body)], { type: "text/csv" }),
  });
}

afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

function stub() {
  vi.stubGlobal("fetch", fetchMock);
}

describe("lib/scraping", () => {
  it("sends the admin's token to the scraping routes and reads JSON", async () => {
    stub();
    answer({ reachable: true });
    expect(await getScrapeStatus("tok")).toEqual({ reachable: true });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/admin\/scraping\/status$/);
    expect(init.method).toBe("GET");
    expect(init.headers.Authorization).toBe("Bearer tok");
    expect(init.body).toBeUndefined();
  });

  it("lists, reads results, cancels and deletes with the right paths and methods", async () => {
    stub();
    answer([]); await listScrapeJobs("t", 5);
    answer({ items: [] }); await getScrapeResults("t", "abc", 7);
    answer({}); await cancelScrapeJob("t", "abc");
    answer(null, { status: 204 }); expect(await deleteScrapeJob("t", "abc")).toBeUndefined();
    const calls = fetchMock.mock.calls.map(([url, init]) => [String(url).replace(/^.*\/admin\/scraping/, ""), init.method]);
    expect(calls).toEqual([["/jobs?limit=5", "GET"], ["/jobs/abc/results?limit=7", "GET"], ["/jobs/abc/cancel", "POST"], ["/jobs/abc", "DELETE"]]);
  });

  it("creates a job with a JSON body", async () => {
    stub();
    answer({ id: "x" });
    const body = { keywords: ["a"], urls: [], target: { selectors: { n: "h1::text" } }, options: { use_proxy: true } };
    await createScrapeJob("t", body);
    const [, init] = fetchMock.mock.calls[0];
    expect(init.method).toBe("POST");
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(init.body)).toEqual(body);
  });

  it("uploads a file as a form with the spec as JSON next to it and sets no content type itself", async () => {
    stub();
    answer({ id: "x" });
    const file = new File(["a\n"], "k.txt");
    await uploadScrapeJob("t", file, { name: "n", target: { selectors: { a: "h1::text" } }, options: {} });
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/jobs\/upload$/);
    expect(init.method).toBe("POST");
    expect(init.headers["Content-Type"]).toBeUndefined(); // the browser adds the multipart boundary
    expect(init.body.get("file")).toBe(file);
    expect(JSON.parse(init.body.get("spec"))).toEqual({ name: "n", target: { selectors: { a: "h1::text" } }, options: {} });
  });

  it("returns the CSV as a file to save", async () => {
    stub();
    answer("keyword\n", { type: "text/csv; charset=utf-8" });
    const blob = await downloadScrapeCsv("t", "abc");
    expect(blob).toBeInstanceOf(Blob);
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/jobs\/abc\/results\?format=csv&limit=10000$/);
  });

  it("turns an error answer into an ApiError with the API's reason, a list of reasons as text, or the status text", async () => {
    stub();
    answer({ detail: "The scraping engine is not reachable." }, { status: 502 });
    await expect(listScrapeJobs("t")).rejects.toMatchObject({ status: 502, message: "The scraping engine is not reachable." });
    answer({ detail: [{ msg: "bad" }] }, { status: 422 });
    await expect(listScrapeJobs("t")).rejects.toThrow('[{"msg":"bad"}]');
    fetchMock.mockResolvedValueOnce({ ok: false, status: 500, statusText: "Server Error", headers: { get: () => null }, json: async () => { throw new Error("no json"); } });
    const err = await listScrapeJobs("t").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 500, message: "Server Error" });
  });
});
