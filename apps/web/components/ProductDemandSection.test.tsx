import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({ default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a> }));

import type React from "react";
import type { ProductDemandTrend } from "@/lib/api";
import { ProductDemandSection, Sparkline } from "@/components/ProductDemandSection";

const item = (over: Partial<ProductDemandTrend> = {}): ProductDemandTrend => ({
  product_id: "p-1", product_name: "Kashmir Willow Cricket Bat", keyword: "cricket bat", read_as: null, score: 71.4,
  direction: "rising", momentum_4w: 0.25, momentum_12w: -0.1, yoy: 0.4, fetched_at: "2026-10-05T00:00:00Z", curve: [10, 20, 30, 40], ...over,
});

describe("ProductDemandSection", () => {
  it("shows each product with its score, direction, momentum and a link to the product", () => {
    render(<ProductDemandSection items={[item(), item({ product_id: "p-2", product_name: "Badminton Racket", score: 38, direction: "falling", momentum_4w: -0.2, curve: [] })]} />);
    expect(screen.getByRole("link", { name: "Kashmir Willow Cricket Bat" }).getAttribute("href")).toBe("/products/p-1");
    expect(screen.getByText("71")).toBeTruthy();
    expect(screen.getByText("Rising")).toBeTruthy();
    expect(screen.getByText("Falling")).toBeTruthy();
    expect(screen.getByText("+25%")).toBeTruthy(); // 4-week momentum
    expect(screen.getAllByText("-10%")).toHaveLength(2); // both products share the same 12-week figure in this fixture
    expect(screen.getByText("-20%")).toBeTruthy();
    expect(screen.getAllByRole("img", { name: /Search interest/ })).toHaveLength(1); // the product with no curve draws none
  });

  it("says when a broader search was read instead of the exact phrase", () => {
    render(<ProductDemandSection items={[item({ keyword: "kashmir willow cricket bat", read_as: "cricket bat" })]} />);
    expect(screen.getByText("Read as the broader search “cricket bat”")).toBeTruthy();
  });

  it("shows n/a for a missing figure, never NaN", () => {
    render(<ProductDemandSection items={[item({ momentum_12w: null, yoy: null })]} />);
    expect(screen.getAllByText("n/a")).toHaveLength(2);
    expect(document.body.textContent).not.toContain("NaN");
  });

  it("renders nothing when no product has a reading yet", () => {
    const { container } = render(<ProductDemandSection items={[]} />);
    expect(container.textContent).toBe("");
  });
});

describe("Sparkline", () => {
  it("draws a line from the first point to the last, highest value at the top", () => {
    const { container } = render(<Sparkline values={[0, 50, 100]} />);
    const points = container.querySelector("polyline")!.getAttribute("points")!.split(" ");
    expect(points).toHaveLength(3);
    expect(points[0].startsWith("0.0,")).toBe(true);
    expect(points[2].startsWith("120.0,")).toBe(true);
    expect(Number(points[2].split(",")[1])).toBeLessThan(Number(points[0].split(",")[1])); // 100 is higher on screen than 0
  });

  it("draws nothing for a single point", () => {
    const { container } = render(<Sparkline values={[5]} />);
    expect(container.querySelector("svg")).toBeNull();
  });
});
