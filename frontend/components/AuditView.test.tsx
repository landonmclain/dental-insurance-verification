import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AuditView } from "./AuditView";

// Fixtures copy the shapes the backend serves (`audit.ts`), not an invented one.
const sampleCards = [
  { id: "card_0000", payer: "Blue Cross Blue Shield", image_url: "/cards/card_0000/image" },
  { id: "card_0001", payer: "BrightSmile Dental", image_url: "/cards/card_0001/image" },
];

const line = (seq: number, over: Record<string, unknown> = {}): Record<string, unknown> => ({
  seq,
  ts: "2026-11-18T10:00:00-06:00",
  card_id: "card_0000",
  job_id: "job-1",
  trace_id: "0123456789abcdef0123456789abcdef",
  category: "pipeline.stage",
  action: "extract",
  status: "ok",
  duration_ms: 10,
  detail: null,
  request: null,
  response: null,
  prev_hash: "a".repeat(64),
  hash: "b".repeat(64),
  ...over,
});

// Route the view's fetch calls: card list, chain verify, and the filtered read.
function mockFetch(
  {
    lines = [line(1), line(2, { category: "stedi.eligibility", action: "271" })],
    total = lines.length,
    ok = true,
  }: { lines?: Record<string, unknown>[]; total?: number; ok?: boolean } = {},
) {
  return vi.fn((url: string) => {
    if (url === "/api/cards") {
      return Promise.resolve({ ok: true, json: async () => sampleCards });
    }
    if (url === "/api/audit/verify") {
      return Promise.resolve({ ok: true, json: async () => ({ ok: true, break_at_seq: 0 }) });
    }
    return Promise.resolve({
      ok,
      json: async () => ({ count: lines.length, total, offset: 0, lines }),
    });
  });
}

const auditCalls = (mock: ReturnType<typeof vi.fn>) =>
  mock.mock.calls.map(([u]) => u).filter((u) => u.startsWith("/api/audit?"));
afterEach(() => {
  vi.restoreAllMocks();
});

describe("AuditView", () => {
  it("shows the chain-intact banner from the verify endpoint", async () => {
    vi.stubGlobal("fetch", mockFetch());
    render(<AuditView />);
    await waitFor(() => expect(screen.getByTestId("chain-ok")).toBeInTheDocument());
    expect(screen.getByText(/Chain intact/)).toBeInTheDocument();
  });

  it("renders stream lines grouped by day, newest first", async () => {
    vi.stubGlobal("fetch", mockFetch());
    render(<AuditView />);
    await screen.findByTestId("audit-content");
    expect(screen.getByTestId("line-1")).toBeInTheDocument();
    expect(screen.getByTestId("line-2")).toBeInTheDocument();
    expect(screen.getByTestId("day-11/18/2026")).toBeInTheDocument();
    expect(screen.getByText("extract")).toBeInTheDocument();
    expect(screen.getByTestId("status-1")).toBeInTheDocument();
  });

  it("excludes http.request by default, matching the endpoint's default", async () => {
    const mock = mockFetch();
    vi.stubGlobal("fetch", mock);
    render(<AuditView />);
    await waitFor(() => expect(auditCalls(mock)).not.toHaveLength(0));
    const query = auditCalls(mock)[0];
    expect(query).not.toContain("category=http.request");
    expect(query).toContain("category=pipeline.stage");
    expect(screen.getByTestId("cat-http.request")).not.toBeChecked();
  });

  it("scopes the read to one card when the card filter is set", async () => {
    const mock = mockFetch();
    vi.stubGlobal("fetch", mock);
    render(<AuditView />);
    // The select is fed by /api/cards, naming payers; options must exist before
    // the change lands.
    await screen.findByText("BrightSmile Dental");
    fireEvent.change(screen.getByTestId("audit-card"), { target: { value: "card_0001" } });
    await waitFor(() => expect(auditCalls(mock)).toHaveLength(2));
    expect(auditCalls(mock)[1]).toContain("card_id=card_0001");
  });

  it("sends a category checkbox change as the served set, and paging pages by offset", async () => {
    const mock = mockFetch({ lines: [line(1)], total: 120 });
    vi.stubGlobal("fetch", mock);
    render(<AuditView />);
    // `http.request` starts unchecked (the default excludes the catch-all);
    // checking it adds it to the served set.
    fireEvent.click(screen.getByTestId("cat-http.request"));
    await waitFor(() => expect(auditCalls(mock)).toHaveLength(2));
    expect(auditCalls(mock)[1]).toContain("category=http.request");

    fireEvent.click(screen.getByTestId("page-next"));
    await waitFor(() => expect(auditCalls(mock)).toHaveLength(3));
    expect(auditCalls(mock)[2]).toContain("offset=50");
    expect(screen.getByTestId("page-label")).toHaveTextContent("page 2 of 3");
  });

  it("shows the count as rows of total", async () => {
    vi.stubGlobal("fetch", mockFetch({ lines: [line(1), line(2)], total: 120 }));
    render(<AuditView />);
    await waitFor(() =>
      expect(screen.getByTestId("audit-count")).toHaveTextContent("2 of 120 lines"),
    );
  });

  it("expands a row that recorded bodies, showing request and response", async () => {
    const withBodies = line(1, {
      request: "<270>",
      response: "<271>",
      detail: { tier: "mock" },
    });
    vi.stubGlobal("fetch", mockFetch({ lines: [withBodies] }));
    render(<AuditView />);
    await screen.findByTestId("line-1");
    fireEvent.click(screen.getByTestId("line-1-summary"));
    await waitFor(() => expect(screen.getByTestId("body-request")).toBeInTheDocument());
    expect(screen.getByTestId("body-response")).toBeInTheDocument();
    expect(screen.getByText("<270>")).toBeInTheDocument();
  });

  it("a row with no bodies is not expandable", async () => {
    vi.stubGlobal("fetch", mockFetch({ lines: [line(3)] }));
    render(<AuditView />);
    await screen.findByTestId("line-3");
    expect(screen.queryByTestId("caret-3")).not.toBeInTheDocument();
    expect(screen.queryByTestId("body-request")).not.toBeInTheDocument();
  });

  it("reports a broken chain with the seq", async () => {
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      if (url === "/api/cards") return Promise.resolve({ ok: true, json: async () => [] });
      if (url === "/api/audit/verify")
        return Promise.resolve({ ok: true, json: async () => ({ ok: false, break_at_seq: 7 }) });
      return Promise.resolve({
        ok: true,
        json: async () => ({ count: 0, total: 0, offset: 0, lines: [] }),
      });
    }));
    render(<AuditView />);
    await waitFor(() => expect(screen.getByTestId("chain-broken")).toBeInTheDocument());
    expect(screen.getByText(/Chain broken at seq 7/)).toBeInTheDocument();
  });
});
