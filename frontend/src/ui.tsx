import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Link, NavLink, useBlocker } from "react-router-dom";
import { api, type Tone } from "./api";

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { tone?: "primary" | "plain" | "danger" };

export function Button({ tone = "plain", className = "", ...props }: ButtonProps) {
  const tones = {
    primary: "bg-primary-fill text-white hover:bg-primary-hover",
    plain: "bg-hover text-ink border border-line hover:bg-line",
    danger: "bg-hover text-error border border-line hover:bg-error-fill hover:text-white",
  };
  return (
    <button
      {...props}
      className={`whitespace-nowrap rounded px-3 py-1 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50 ${tones[tone]} ${className}`}
    />
  );
}

/** A link that looks like a button. */
export function ButtonLink({ to, children }: { to: string; children: ReactNode }) {
  return <Link to={to} className="whitespace-nowrap rounded border border-line bg-hover px-3 py-1 text-sm font-medium text-ink hover:bg-line">{children}</Link>;
}

export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  const tones = {
    good: "bg-success-fill text-white",
    busy: "bg-queue-fill text-white",
    bad: "bg-error-fill text-white",
    muted: "bg-neutral-fill text-white",
  };
  return <span className={`whitespace-nowrap rounded px-1.5 py-0.5 text-xs ${tones[tone]}`}>{children}</span>;
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return <p role="alert" className="my-2 break-words rounded border border-error-fill bg-error-fill/15 px-3 py-2 text-sm text-error">{(error as Error).message}</p>;
}

/** A window over the page. It holds the keyboard focus and gives it back on closing; Escape closes it. */
export function Dialog({ title, onClose, wide, bare, children }: {
  title: string; onClose: () => void; wide?: boolean; bare?: boolean; children: ReactNode;  // bare: no title bar, the content has its own
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const dialog = ref.current!;
    dialog.showModal();
    return () => { dialog.close(); before?.focus?.(); };
  }, []);
  return (
    <dialog ref={ref} aria-label={title} onCancel={(e) => { e.preventDefault(); onClose(); }}
      onMouseDown={(e) => { if (e.target === ref.current) onClose(); }}
      className={`m-auto max-h-[92dvh] w-full rounded-xl border border-line bg-main p-0 text-ink backdrop:bg-black/70 max-sm:mb-0 max-sm:max-w-full max-sm:rounded-b-none ${
        wide ? "sm:max-w-5xl" : "sm:max-w-3xl"}`}>
      <div className="flex max-h-[92dvh] flex-col">
        {!bare && <div className="flex items-center gap-2 border-b border-line px-5 py-3">
          <h1 className="min-w-0 flex-1 truncate !text-base">{title}</h1>
          <Button onClick={onClose}>Close</Button>
        </div>}
        <div className={`overflow-y-auto ${bare ? "" : "p-5"}`}>{children}</div>
      </div>
    </dialog>
  );
}

/** Tabs that are pages of their own, so each has an address. */
export function TabLinks({ tabs }: { tabs: { to: string; label: string; count?: number }[] }) {
  return (
    <nav className="mb-4 flex flex-wrap gap-x-1 border-b border-line">
      {tabs.map((t) => (
        <NavLink key={t.to} to={t.to} end
          className={({ isActive }) => `whitespace-nowrap border-b-2 px-3 py-2 text-sm ${
            isActive ? "border-brand text-brand" : "border-transparent text-muted hover:text-ink"}`}>
          {t.label}{!!t.count && <Count n={t.count} />}
        </NavLink>
      ))}
    </nav>
  );
}

export function Count({ n }: { n: number }) {
  return <span className="ml-1.5 rounded-full bg-neutral-fill px-1.5 py-0.5 text-xs text-white">{n}</span>;
}

export function Loading({ children = "Loading…" }: { children?: ReactNode }) {
  return <p role="status" className="py-4 text-sm text-muted">{children}</p>;
}

/** While a form has edits that are not saved, leaving the page or tab asks first. */
export function useUnsaved(dirty: boolean) {
  const blocker = useBlocker(({ currentLocation, nextLocation }) =>
    dirty && (currentLocation.pathname !== nextLocation.pathname || currentLocation.hash !== nextLocation.hash));
  useEffect(() => {
    if (blocker.state !== "blocked") return;
    if (confirm("Leave without saving? Your changes are lost.")) blocker.proceed(); else blocker.reset();
  }, [blocker]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded border border-dashed border-line px-4 py-8 text-center text-sm text-muted">{children}</p>;
}

/** A mutation that calls the API, then refetches the given query keys. */
export function useAction<V = void>(run: (value: V) => Promise<unknown>, refresh: string[][] = []) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: run,
    // After a failure too: part of the work may have been done.
    onSettled: () => Promise.all(refresh.map((key) => client.invalidateQueries({ queryKey: key }))),
  });
}

export const post = (path: string, body: unknown = {}) => api(path, { method: "POST", body });

export function bytes(n: number) {
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)} GB`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(0)} MB`;
  return `${Math.max(1, Math.round(n / 1e3))} KB`;
}
