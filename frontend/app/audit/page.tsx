import { AuditView } from "../../components/AuditView";
import { BackLink } from "../../components/BackLink";
import { AboutModal } from "../../components/AboutModal";
import ThemeToggle from "../../components/theme/ThemeToggle";

export default function AuditPage() {
  return (
    <main className="min-h-screen bg-slate-50 text-slate-900 dark:bg-neutral-950 dark:text-neutral-100">
      <header className="flex items-center justify-between border-b bg-white px-6 py-4 dark:border-neutral-800 dark:bg-neutral-900">
        <h1 className="text-xl font-semibold">Audit log</h1>
        <div className="flex items-center gap-2">
          <ThemeToggle />
          <AboutModal />
        </div>
      </header>
      <div className="mx-auto max-w-5xl px-6 py-5">
        <div className="mb-4">
          <BackLink label="← Back to demo" />
        </div>
        <AuditView />
      </div>
    </main>
  );
}
