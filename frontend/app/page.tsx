import VerificationDemo from "../components/VerificationDemo";
import { AboutModal } from "../components/AboutModal";
import ThemeToggle from "../components/theme/ThemeToggle";

export default function Home() {
  return (
    <main className="min-h-screen bg-slate-50 text-slate-900 dark:bg-neutral-950 dark:text-neutral-100">
      <header className="flex items-center justify-between border-b bg-white px-6 py-4 dark:border-neutral-800 dark:bg-neutral-900">
        <h1 className="text-xl font-semibold">Dental Insurance Verification</h1>
        <div className="flex items-center gap-2">
          <a
            href="/audit"
            className="rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-600 hover:border-blue-300 hover:text-blue-600 dark:border-neutral-700 dark:text-neutral-400 dark:hover:border-blue-500 dark:hover:text-blue-400"
          >
            Audit log
          </a>
          <ThemeToggle />
          <AboutModal />
        </div>
      </header>
      <VerificationDemo />
    </main>
  );
}
