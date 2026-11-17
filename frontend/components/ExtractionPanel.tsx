"use client";

import type { ExtractionResult } from "./VerificationDemo";

export function ExtractionPanel({ result }: { result: ExtractionResult }) {
  const fields = [
    ["Member ID", result.card.member_id, "member_id"] as const,
    ["Group ID", result.card.group_id, "group_id"] as const,
    ["Payer ID", result.card.payer_id, "payer_id"] as const,
    ["Payer", result.card.payer_name, "payer_name"] as const,
    ["Plan", result.card.plan_name, "plan_name"] as const,
    [
      "Subscriber",
      [result.card.subscriber_first, result.card.subscriber_last]
        .filter(Boolean)
        .join(" ") || undefined,
    ] as const,
    [
      "Address",
      [
        result.card.subscriber_address_line1,
        result.card.subscriber_address_city,
        result.card.subscriber_address_state,
        result.card.subscriber_address_zip,
      ]
        .filter(Boolean)
        .join(", ") || undefined,
    ],
  ].filter(([, v]) => v !== undefined && v !== "");

  const selfVals = Object.values(result.self_confidence);
  const selfMean = selfVals.length
    ? selfVals.reduce((a, b) => a + b, 0) / selfVals.length
    : 0;

  return (
    <details className="rounded-xl border bg-neutral-950 p-4 dark:border-neutral-800">
      <summary className="cursor-pointer text-sm font-semibold text-neutral-300">
        Raw OCR / VLM output
      </summary>
      <div className="mt-3 space-y-3 text-xs text-neutral-200">
        <div className="flex gap-4">
          <span>
            tier: <span className="font-mono">{result.tier}</span>
          </span>
          <span>
            confidence:{" "}
            <span className="font-mono">{selfMean.toFixed(2)}</span>
          </span>
        </div>
        <table className="w-full text-left">
          <thead>
            <tr className="text-neutral-500">
              <th className="py-1 pr-3 text-left font-medium">Field</th>
              <th className="py-1 pr-3 text-left font-medium">Value</th>
              <th className="py-1 text-left font-medium">Confidence</th>
            </tr>
          </thead>
          <tbody>
            {fields.map(([label, value, key]) => (
              <tr key={label} className="border-b border-neutral-800 last:border-0">
                <td className="py-1 pr-3 text-neutral-400">{label}</td>
                <td className="py-1 pr-3 font-mono">{value}</td>
                <td className="py-1 pr-3 font-mono text-neutral-400">
                  {key ? (result.self_confidence[key]?.toFixed(2) ?? "-") : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {result.raw_text && (
          <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words font-mono text-neutral-300">
            {result.raw_text}
          </pre>
        )}
      </div>
    </details>
  );
}
