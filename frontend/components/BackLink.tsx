"use client";

import { useRouter } from "next/navigation";

/**
 * Breadcrumb-style back action for module pages. Uses browser history
 * (`router.back`) so the demo's card selection survives going back; a plain
 * `href="/"` reloads the demo fresh and drops it.
 */
export function BackLink({ label = "← Back" }: { label?: string }) {
  const router = useRouter();
  return (
    <button
      type="button"
      onClick={() => router.back()}
      className="text-sm text-slate-600 hover:text-blue-600 dark:text-neutral-300 dark:hover:text-blue-400"
    >
      {label}
    </button>
  );
}
