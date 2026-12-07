"use client";

import { useEffect, useState } from "react";

import { RawBlock } from "./RawBlock";
import type { AuditLine, AuditPage, AuditVerify } from "./audit";

/** The categories the instrumented write points produce, as the stream's own
 * filter values — the same set the middleware and stages log. */
const CATEGORIES = [
  "ui.action",
  "pipeline.stage",
  "stedi.eligibility",
  "model.call",
  "model.ask",
  "http.request",
];

/** The default checkbox set: every category checked except `http.request`, the
 * middleware's catch-all the frontend's own polling fills the stream with. The
 * backend excludes it the same way when no category is named, so the page's
 * default and the endpoint's default are the same view. */
const DEFAULT_CATEGORIES = CATEGORIES.filter((c) => c !== "http.request");

/** Max lines per page — the endpoint's own `limit` parameter. */
const PAGE_SIZES = [10, 25, 50, 100, 200];

const DEFAULT_SIZE = 50;

/** The sample cards the filter select lists, as /api/cards serves them. */
interface CardInfo {
  id: string;
  payer: string | null;
  image_url: string;
}

// Status colors, the demo's tones: ok green, refused amber, error red. A stream
// line is a fact, not a step, so the color carries the status code only.
const STATUS_TONE: Record<string, string> = {
  ok: "bg-emerald-500",
  refused: "bg-amber-400",
  error: "bg-red-500",
};

const mmdd = (iso: string) =>
  [iso.slice(5, 7), iso.slice(8, 10), iso.slice(0, 4)].join("/");

const tsShort = (ts: string) => `${mmdd(ts.slice(0, 10))} ${ts.slice(11, 19)}`;

/** Trace ids are 32-hex: the header shows a readable prefix, the row body and
 * the title carry the full id. */
const traceShort = (id: string) => id.slice(0, 8);

/** Group newest-first rows by day. A stream filtered to one card can jump
 * days, so days key the groups (newest first) and a day appears once. */
function groupByDay(rows: AuditLine[]) {
  const groups: { day: string; rows: AuditLine[] }[] = [];
  const byDay = new Map<string, AuditLine[]>();
  for (const r of rows) {
    const day = r.ts.slice(0, 10);
    const seen = byDay.get(day);
    if (seen) seen.push(r);
    else {
      byDay.set(day, [r]);
      groups.push({ day, rows: byDay.get(day)! });
    }
  }
  return groups;
}

/** One stream line: header, and the bodies the action recorded, expandable.
 * Only rows that recorded bodies are expandable, so only they get the caret and
 * the pointer — the same `group` details convention (a caret that rotates when
 * open) the panels established, applied to the stream. */
function LineRow({ line }: { line: AuditLine }) {
  const hasBody = line.detail !== null || line.request !== null || line.response !== null;
  return (
    <details
      data-testid={`line-${line.seq}`}
      className="group rounded-lg border border-zinc-200 bg-white px-3 py-2 dark:border-neutral-800 dark:bg-neutral-900"
    >
      <summary
        data-testid={`line-${line.seq}-summary`}
        className={`flex flex-wrap items-baseline gap-x-3 text-xs ${
          hasBody ? "cursor-pointer" : "cursor-default"
        }`}
      >
        {/* The caret slot on every row, fixed-width, so the timestamp column
            aligns whether the row is expandable. */}
        <span data-testid={`caret-slot-${line.seq}`} className="h-3.5 w-3.5 shrink-0">
          {hasBody && (
            <svg
              data-testid={`caret-${line.seq}`}
              className="h-3.5 w-3.5 text-zinc-400 transition-transform group-open:rotate-90 dark:text-neutral-500"
              viewBox="0 0 20 20"
              fill="currentColor"
              aria-hidden="true"
            >
              <path
                fillRule="evenodd"
                d="M7.21 14.77a.75.75 0 01.02-1.06L11.168 10 7.23 6.29a.75.75 0 111.04-1.08l4.5 4.25a.75.75 0 010 1.08l-4.5 4.25a.75.75 0 01-1.06-.02z"
                clipRule="evenodd"
              />
            </svg>
          )}
        </span>
        <span className="font-mono text-zinc-500 dark:text-zinc-400">
          {tsShort(line.ts)}
        </span>
        <span className="rounded bg-zinc-100 px-1.5 font-medium text-zinc-600 dark:bg-neutral-800 dark:text-zinc-300">
          {line.category}
        </span>
        <span className="font-semibold">{line.action}</span>
        <span
          data-testid={`status-${line.seq}`}
          className={`h-2 w-2 rounded-full ${
            STATUS_TONE[line.status] ?? "bg-zinc-300 dark:bg-neutral-600"
          }`}
        />
        {line.card_id && (
          <span className="text-zinc-600 dark:text-zinc-300">
            {line.card_id}
            {line.job_id ? ` · ${line.job_id}` : ""}
          </span>
        )}
        {line.trace_id && (
          <span
            data-testid={`trace-${line.seq}`}
            title={line.trace_id}
            className="font-mono text-zinc-400 dark:text-zinc-500"
          >
            {traceShort(line.trace_id)}
          </span>
        )}
        {line.duration_ms !== null && (
          <span className="text-zinc-500 dark:text-zinc-400">
            {line.duration_ms} ms
          </span>
        )}
      </summary>
      {hasBody && (
        <div className="mt-3 space-y-2">
          {line.detail !== null && (
            <RawBlock
              label="detail"
              content={JSON.stringify(line.detail, null, 2)}
              testId="body-detail"
            />
          )}
          {line.request !== null && (
            <RawBlock label="request" content={line.request} testId="body-request" />
          )}
          {line.response !== null && (
            <RawBlock label="response" content={line.response} testId="body-response" />
          )}
          <RawBlock
            label="trace & hash"
            content={JSON.stringify(
              { trace_id: line.trace_id, prev_hash: line.prev_hash, hash: line.hash },
              null,
              2,
            )}
            testId="body-hash"
          />
        </div>
      )}
    </details>
  );
}

/**
 * The audit log view: one canonical stream, one page. The filtered read is a
 * filter of the same append-only file, and the chain-verify banner shows the
 * tamper check the stream exists for. Newest-first, one page at a time, as the
 * endpoint serves it: page size is the endpoint's `limit`, and prev/next page
 * through it by `offset` against the `total` the endpoint reports.
 */
export function AuditView() {
  const [card, setCard] = useState("");
  const [categories, setCategories] = useState<string[]>(DEFAULT_CATEGORIES);
  const [size, setSize] = useState(DEFAULT_SIZE);
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<AuditPage | null>(null);
  const [verify, setVerify] = useState<AuditVerify | null>(null);
  const [cards, setCards] = useState<CardInfo[]>([]);

  useEffect(() => {
    fetch("/api/cards")
      .then((r) => (r.ok ? r.json() : []))
      .then(setCards)
      .catch(() => setCards([]));
    fetch("/api/audit/verify")
      .then((r) => r.json())
      .then(setVerify)
      .catch(() => setVerify(null));
  }, []);

  const load = async () => {
    // Categories as the endpoint takes them: one repeated `category` param per
    // checked box. Uncheck every box to send all of them — the unfiltered
    // stream, the catch-all included.
    const served = categories.length > 0 ? categories : CATEGORIES;
    const q = new URLSearchParams();
    q.set("limit", String(size));
    q.set("offset", String(offset));
    if (card) q.set("card_id", card);
    for (const c of served) q.append("category", c);
    const res = await fetch(`/api/audit?${q}`);
    if (res.ok) setPage(await res.json());
  };

  useEffect(() => {
    load();
  }, [card, categories, size, offset]);

  const rows = page?.lines ?? [];
  const total = page?.total ?? 0;
  const loading = page === null;

  const pageNow = Math.floor(offset / size) + 1;
  const pages = Math.max(1, Math.ceil(total / size));

  return (
    <div>
      {verify &&
        (verify.ok ? (
          <div
            data-testid="chain-ok"
            className="rounded-lg border border-emerald-300 bg-emerald-50 px-4 py-2 text-sm text-emerald-700 dark:border-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
          >
            Chain intact — every line's hash matches its content.
          </div>
        ) : (
          <div
            data-testid="chain-broken"
            className="rounded-lg border border-red-300 bg-red-50 px-4 py-2 text-sm text-red-700 dark:border-red-700 dark:bg-red-950 dark:text-red-300"
          >
            Chain broken at seq {verify.break_at_seq} — a recorded line no
            longer matches its hash.
          </div>
        ))}

      {/* Filters are the endpoint's own parameters: the card scopes the stream,
          the category checkboxes set the served category set, page size the
          limit. Changing any of them returns to the newest page. */}
      <div className="mt-4 flex flex-wrap items-center gap-3 text-sm">
        <select
          data-testid="audit-card"
          value={card}
          onChange={(e) => {
            setOffset(0);
            setCard(e.target.value);
          }}
          className="rounded-lg border border-zinc-300 bg-white px-2 py-1.5 dark:border-neutral-700 dark:bg-neutral-900"
        >
          <option value="">All cards</option>
          {cards.map((c) => (
            <option key={c.id} value={c.id}>
              {c.payer ?? c.id}
            </option>
          ))}
        </select>
        <div
          data-testid="audit-categories"
          className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs"
        >
          {CATEGORIES.map((c) => (
            <label
              key={c}
              className="flex items-center gap-1.5 text-zinc-600 dark:text-zinc-300"
            >
              <input
                type="checkbox"
                data-testid={`cat-${c}`}
                checked={categories.includes(c)}
                onChange={() => {
                  setOffset(0);
                  setCategories((prev) =>
                    prev.includes(c) ? prev.filter((x) => x !== c) : [...prev, c],
                  );
                }}
                className="h-3.5 w-3.5 rounded"
              />
              {c}
            </label>
          ))}
        </div>
        <select
          data-testid="audit-size"
          value={String(size)}
          onChange={(e) => {
            setOffset(0);
            setSize(Number(e.target.value));
          }}
          className="rounded-lg border border-zinc-300 bg-white px-2 py-1.5 dark:border-neutral-700 dark:bg-neutral-900"
        >
          {PAGE_SIZES.map((n) => (
            <option key={n} value={n}>
              {n} lines
            </option>
          ))}
        </select>
        <span data-testid="audit-count" className="text-zinc-500 dark:text-zinc-400">
          {rows.length} of {total} line{rows.length === 1 ? "" : "s"}
        </span>
      </div>

      <div className="mt-3 flex items-center gap-3 text-sm">
        <button
          data-testid="page-prev"
          disabled={offset === 0}
          onClick={() => setOffset(Math.max(0, offset - size))}
          className="rounded-lg border border-zinc-200 bg-white px-3 py-1.5 font-medium text-zinc-700 disabled:opacity-40 dark:border-neutral-700 dark:bg-neutral-900 dark:text-neutral-300"
        >
          ← Newer
        </button>
        <span data-testid="page-label" className="text-zinc-500 dark:text-zinc-400">
          page {pageNow} of {pages}
        </span>
        <button
          data-testid="page-next"
          disabled={offset + size >= total}
          onClick={() => setOffset(offset + size)}
          className="rounded-lg border border-zinc-200 bg-white px-3 py-1.5 font-medium text-zinc-700 disabled:opacity-40 dark:border-neutral-700 dark:bg-neutral-900 dark:text-neutral-300"
        >
          Older →
        </button>
      </div>

      <div className="mt-4" data-testid="audit-content">
        {loading ? (
          <p className="text-zinc-500">Loading…</p>
        ) : rows.length === 0 ? (
          <p className="text-zinc-500">No lines match the filters.</p>
        ) : (
          groupByDay(rows).map((g) => (
            <div key={g.day}>
              <div
                data-testid={`day-${mmdd(g.day)}`}
                className="mb-2 mt-4 text-xs font-semibold uppercase text-zinc-500 dark:text-zinc-400"
              >
                {mmdd(g.day)}
              </div>
              <div className="space-y-2">
                {g.rows.map((r) => (
                  <LineRow key={r.seq} line={r} />
                ))}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
