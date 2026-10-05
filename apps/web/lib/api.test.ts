import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, getPricePosition, startPriceTracking, stopPriceTracking } from "@/lib/api";
import { getSession, setSession } from "@/lib/session";

const fetchMock = vi.fn();

function reply(status: number, body?: unknown, { json = true }: { json?: boolean } = {}) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    statusText: `status ${status}`,
    json: () => (json ? Promise.resolve(body) : Promise.reject(new Error("not json"))),
  } as unknown as Response);
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

describe("the API wrapper", () => {
  it("sends the bearer token and uses GET by default", async () => {
    fetchMock.mockReturnValue(reply(200, { state: "not_tracked" }));
    const result = await getPricePosition("tok123", "p-1");
    expect(result).toEqual({ state: "not_tracked" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/products\/p-1\/price-position$/);
    expect(init.method).toBe("GET");
    expect(init.headers.Authorization).toBe("Bearer tok123");
  });

  it("uses POST for an action and DELETE for a removal, and a 204 resolves to nothing", async () => {
    fetchMock.mockReturnValueOnce(reply(200, { state: "waiting" })).mockReturnValueOnce(reply(204));
    await startPriceTracking("t", "p-1");
    await expect(stopPriceTracking("t", "p-1")).resolves.toBeUndefined();
    expect(fetchMock.mock.calls.map(([, init]) => init.method)).toEqual(["POST", "DELETE"]);
  });

  it("raises the API's own message as an ApiError with the status", async () => {
    fetchMock.mockReturnValue(reply(409, { detail: "You can follow prices for up to 60 products." }));
    const error = await startPriceTracking("t", "p-1").catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(409);
    expect(error.message).toBe("You can follow prices for up to 60 products.");
  });

  it("falls back to the status text when the error body is not JSON", async () => {
    fetchMock.mockReturnValue(reply(502, undefined, { json: false }));
    const error = await getPricePosition("t", "p-1").catch((e) => e);
    expect(error).toMatchObject({ status: 502, message: "status 502" });
  });

  it("turns a structured (non-text) error detail into readable text", async () => {
    fetchMock.mockReturnValue(reply(422, { detail: [{ loc: ["body", "price"], msg: "bad" }] }));
    const error = await getPricePosition("t", "p-1").catch((e) => e);
    expect(error.message).toContain("bad");
  });
});

describe("a suspended organization", () => {
  it("ends the session and goes to sign-in", async () => {
    setSession({ accessToken: "tok", organizationId: "org", role: "client_admin" });
    const location = { href: "/products" };
    vi.stubGlobal("location", location);
    fetchMock.mockReturnValue(reply(403, { detail: "This organization is suspended. Please contact support." }));
    await getPricePosition("tok", "p-1").catch(() => undefined);
    expect(getSession()).toBeNull();
    expect(location.href).toBe("/login");
  });

  it("does not sign anyone out for an ordinary 403", async () => {
    setSession({ accessToken: "tok", organizationId: "org", role: "client_viewer" });
    fetchMock.mockReturnValue(reply(403, { detail: "Insufficient role" }));
    await startPriceTracking("tok", "p-1").catch(() => undefined);
    expect(getSession()).not.toBeNull();
  });
});
