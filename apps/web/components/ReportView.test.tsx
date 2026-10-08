import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ReportView } from "@/components/ReportView";

describe("ReportView", () => {
  it("shows the stored HTML in a frame that cannot run scripts or touch the app", () => {
    render(<ReportView html="<h1>Trend Intelligence Digest</h1><ul><li>yoga mat</li></ul>" title="Digest" />);
    const frame = screen.getByTitle("Digest") as HTMLIFrameElement;
    expect(frame.tagName).toBe("IFRAME");
    const sandbox = frame.getAttribute("sandbox") ?? "";
    expect(sandbox).not.toMatch(/allow-scripts|allow-same-origin|allow-top-navigation/); // nothing that could run or reach the page around it
    expect(sandbox).toContain("allow-popups"); // links still open, in a new tab
    const doc = frame.getAttribute("srcdoc") ?? "";
    expect(doc).toContain("<h1>Trend Intelligence Digest</h1>");
    expect(doc).toContain('<base target="_blank">');
  });

  it("does not turn markup it was given into anything the page itself renders", () => {
    const { container } = render(<ReportView html={'<img src=x onerror="alert(1)"><script>alert(2)</script>'} />);
    expect(container.querySelector("script")).toBeNull(); // it is text inside the frame's srcdoc, not part of this page
    expect(container.querySelector("img")).toBeNull();
  });
});
