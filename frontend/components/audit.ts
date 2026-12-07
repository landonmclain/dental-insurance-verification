// The canonical audit stream, as the backend serves it. The view is a filter of
// one append-only file, so the read returns the same line record: `/audit`
// (filtered pages) and `/audit/raw` (the tail). Fixtures in tests copy these
// shapes, not an invented one.

/** One audit line: a server action, with the bodies it recorded. */
export interface AuditLine {
  seq: number;
  ts: string;
  card_id: string | null;
  job_id: string | null;
  trace_id: string | null;
  category: string;
  action: string;
  /** `ok`, `error`, or `refused`. */
  status: string;
  duration_ms: number | null;
  /** The artifact or key the action produced; null when there was none. */
  detail: unknown;
  /** Full request body, X12 or JSON text; null for actions that sent none. */
  request: string | null;
  /** Full response body; null for actions that returned none. */
  response: string | null;
  prev_hash: string;
  hash: string;
}

/** `GET /audit` and `GET /audit/raw` — one page, newest first. `total` counts
 * all matches, so prev/next paging is addressable. */
export interface AuditPage {
  count: number;
  total: number;
  offset: number;
  lines: AuditLine[];
}

/** `GET /audit/verify` — the tamper check. `break_at_seq` is 0 when intact. */
export interface AuditVerify {
  ok: boolean;
  break_at_seq: number;
}
