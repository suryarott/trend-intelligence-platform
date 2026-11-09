import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ThemeProvider, ThemeToggle } from "@/components/ThemeToggle";
import { apply, resolve, storedChoice, THEME_KEY } from "@/lib/theme";

function prefersLight(light: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: light && q.includes("light"), addEventListener: vi.fn(), removeEventListener: vi.fn() }));
}

beforeEach(() => { localStorage.clear(); prefersLight(false); });
afterEach(() => { vi.unstubAllGlobals(); delete document.documentElement.dataset.theme; });

describe("lib/theme", () => {
  it("follows the device unless the choice is light or dark, and remembers only an explicit choice", () => {
    expect(resolve("system")).toBe("dark");
    prefersLight(true);
    expect(resolve("system")).toBe("light");
    expect(resolve("dark")).toBe("dark");
    expect(apply("light")).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(localStorage.getItem(THEME_KEY)).toBe("light");
    apply("system");
    expect(localStorage.getItem(THEME_KEY)).toBeNull();
    localStorage.setItem(THEME_KEY, "nonsense");
    expect(storedChoice()).toBe("system");
  });
});

describe("ThemeToggle", () => {
  it("cycles follow device -> light -> dark -> follow device and switches the page", async () => {
    render(<ThemeProvider><ThemeToggle /></ThemeProvider>);
    const button = await screen.findByRole("button", { name: /Theme: follow device/ });
    act(() => { fireEvent.click(button); });
    expect(document.documentElement.dataset.theme).toBe("light");
    act(() => { fireEvent.click(screen.getByRole("button", { name: /Theme: light/ })); });
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem(THEME_KEY)).toBe("dark");
    act(() => { fireEvent.click(screen.getByRole("button", { name: /Theme: dark/ })); });
    expect(localStorage.getItem(THEME_KEY)).toBeNull();
  });
});
