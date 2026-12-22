import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, type ButtonHTMLAttributes, type ReactNode } from "react";
import { api } from "./api";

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

export function Badge({ tone, children }: { tone: "good" | "busy" | "bad" | "muted"; children: ReactNode }) {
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
  return <p className="my-2 rounded border border-error-fill bg-error-fill/15 px-3 py-2 text-sm text-error">{(error as Error).message}</p>;
}

/** A window over the page. Escape, the backdrop and the Close button all close it. */
export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const close = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-20 flex items-end justify-center bg-black/70 sm:items-center sm:p-6" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}
        className="flex max-h-full w-full max-w-5xl flex-col rounded-t-xl border border-line bg-main sm:rounded-xl">
        <div className="flex items-center gap-2 border-b border-line px-5 py-3">
          <h1 className="min-w-0 flex-1 truncate !text-base">{title}</h1>
          <Button onClick={onClose}>Close</Button>
        </div>
        <div className="overflow-y-auto p-5">{children}</div>
      </div>
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded border border-dashed border-line px-4 py-8 text-center text-sm text-muted">{children}</p>;
}

/** A mutation that calls the API, then refetches the given query keys. */
export function useAction<V = void>(run: (value: V) => Promise<unknown>, refresh: string[][] = []) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSuccess: () => Promise.all(refresh.map((key) => client.invalidateQueries({ queryKey: key }))),
  });
}

export const post = (path: string, body: unknown = {}) => api(path, { method: "POST", body });

export function bytes(n: number) {
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)} GB`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(0)} MB`;
  return `${Math.max(1, Math.round(n / 1e3))} KB`;
}
