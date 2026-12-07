// The shared raw-document viewer. Every JSON / X12 block in the app reads the
// same way: a collapsible details, the dark panel, and the monospace
// preformatted content — wrapped, scrollable, bounded.
export function RawBlock({
  label,
  content,
  testId,
  open,
}: {
  label: string;
  content: string;
  testId?: string;
  open?: boolean;
}) {
  return (
    <details
      data-testid={testId}
      open={open}
      className="rounded-xl border bg-neutral-950 p-4 dark:border-neutral-800"
    >
      <summary className="cursor-pointer text-sm font-semibold text-neutral-300">
        {label}
      </summary>
      <pre className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-neutral-200">
        {content}
      </pre>
    </details>
  );
}
