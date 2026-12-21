import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type SearchResult, type SeriesSummary } from "../api";
import { Badge, Button, Empty, ErrorNote, post, useAction } from "../ui";

type Row = {
  folder_id: string; folder: string; key: string; title: string; kind: "comic" | "manga"; year: number | null;
  file_count: number; sample: string[]; series_id: number | null; series: string | null;
};
type Result = {
  series_id: number; series: string;
  moved: { file: string; to: string; converted?: boolean }[]; skipped: { file: string; reason: string }[];
};

type Scan = { rows: Row[]; skipped: { unreadable: { folder: string; error: string }[]; other_files: Record<string, number> } };

function FileList({ result, done }: { result: Result; done: boolean }) {
  return (
    <div className="mt-2 rounded border border-line bg-dark/60 p-3 text-sm">
      <p>
        {done ? "Moved" : "Will move"} {result.moved.length} file(s) into <b>{result.series}</b>
        {result.skipped.length > 0 && <>; {result.skipped.length} {done ? "left" : "will stay"} in place</>}.
      </p>
      <ul className="mt-2 max-h-56 overflow-y-auto text-xs">
        {result.moved.map((m) => (
          <li key={m.file} className="break-all border-t border-line py-1">
            <span className="text-muted">{m.file}</span> → {m.to}
            {m.converted && <span className="text-queue"> ({done ? "converted to CBZ, verified" : "will be converted to CBZ"})</span>}
          </li>
        ))}
        {result.skipped.map((s) => (
          <li key={s.file} className="break-all border-t border-line py-1 text-warning">{s.file}: {s.reason}</li>
        ))}
      </ul>
    </div>
  );
}

function ImportRow({ row, monitor, search, library, onSettled }: {
  row: Row; monitor: boolean; search: boolean; library: SeriesSummary[]; onSettled: () => void;
}) {
  const [title, setTitle] = useState(row.title);
  const [kind, setKind] = useState(row.kind);
  const [asked, setAsked] = useState<{ title: string; kind: string } | null>(null);
  const [choice, setChoice] = useState(row.series_id ? `s${row.series_id}` : "");
  const [plan, setPlan] = useState<Result | null>(null);
  const [done, setDone] = useState<Result | null>(null);

  useEffect(() => { if (search && !asked && !row.series_id) setAsked({ title, kind }); }, [search]);
  const found = useQuery({
    queryKey: ["import-suggest", asked, row.year],
    queryFn: () => api<{ results: SearchResult[]; errors: string[] }>(
      `/import/suggest?kind=${asked!.kind}&title=${encodeURIComponent(asked!.title)}${row.year ? `&year=${row.year}` : ""}`),
    enabled: !!asked, staleTime: Infinity, retry: false,
  });
  useEffect(() => {
    if (!asked || found.isFetching) return;
    if (found.data?.results.length && !choice) {
      const r = found.data.results[0];
      setChoice(r.series_id ? `s${r.series_id}` : `${r.provider}|${r.provider_id}`);
    }
    onSettled();
  }, [found.isFetching, asked]);

  const body = (dry_run: boolean) => ({
    folder_id: row.folder_id, key: row.key, monitor, dry_run, as_issues: asIssues,
    ...(choice[0] === "s" && !choice.includes("|")
      ? { series_id: Number(choice.slice(1)) }
      : { provider: choice.split("|")[0], provider_id: choice.split("|")[1] }),
  });
  const [asIssues, setAsIssues] = useState(false);
  const preview = useAction(() => post("/import", body(true)).then((r) => setPlan(r as Result)), [["series"]]);
  const run = useAction(() => post("/import", body(false)).then((r) => { setDone(r as Result); setPlan(null); }),
    [["series"], ["import-folders"]]);

  if (done) {
    return (
      <div className="px-3 py-3">
        <div className="flex items-center gap-2 text-sm">
          <Badge tone="good">Imported</Badge>
          <Link className="text-primary hover:underline" to={`/series/${done.series_id}`}>{done.series}</Link>
        </div>
        <FileList result={done} done />
      </div>
    );
  }
  return (
    <div className="px-3 py-3">
      <div className="break-all text-sm font-medium">{row.folder === "." ? "(library root)" : row.folder}</div>
      <div className="text-xs text-muted">{row.file_count} file(s), for example {row.sample[0]?.split("/").pop()}</div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <input className="w-64" value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Series name to search for" />
        <select value={kind} onChange={(e) => setKind(e.target.value as Row["kind"])} aria-label="Type">
          <option value="comic">Comic</option>
          <option value="manga">Manga</option>
        </select>
        <Button disabled={!title.trim() || found.isFetching} onClick={() => { setChoice(""); setPlan(null); setAsked({ title: title.trim(), kind }); }}>
          {found.isFetching ? "Searching…" : "Find match"}
        </Button>
        <select className="min-w-64 flex-1" value={choice} onChange={(e) => { setChoice(e.target.value); setPlan(null); }} aria-label="Series">
          <option value="">{asked && !found.isFetching && !found.data?.results.length ? "No match found" : "Choose a series…"}</option>
          {library.length > 0 && (
            <optgroup label="In library">
              {library.map((s) => <option key={s.id} value={`s${s.id}`}>{s.title}{s.year ? ` (${s.year})` : ""}</option>)}
            </optgroup>
          )}
          {found.data?.results.filter((r) => !r.series_id).map((r) => (
            <option key={`${r.provider}|${r.provider_id}`} value={r.series_id ? `s${r.series_id}` : `${r.provider}|${r.provider_id}`}>
              {[`${r.title}${r.year ? ` (${r.year})` : ""}`, r.publisher, r.issue_count != null && `${r.issue_count} issues`,
                r.series_id ? "in library" : r.provider].filter(Boolean).join(" · ")}
            </option>
          ))}
        </select>
        {plan
          ? <Button tone="primary" disabled={run.isPending || plan.moved.length === 0} onClick={() => run.mutate()}>
              {run.isPending ? "Importing…" : `Import ${plan.moved.length} file(s)`}
            </Button>
          : <Button disabled={!choice || preview.isPending} onClick={() => preview.mutate()}>{preview.isPending ? "Checking…" : "Preview"}</Button>}
      </div>
      <label className="mt-2 flex items-center gap-2 text-xs text-muted">
        <input type="checkbox" checked={asIssues} onChange={(e) => { setAsIssues(e.target.checked); setPlan(null); }} />
        These files are single issues, not volumes or collected editions (reads “v02” or “TPB 3” as an issue number)
      </label>
      <ErrorNote error={found.error ?? preview.error ?? run.error} />
      {found.data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
      {plan && <FileList result={plan} done={false} />}
    </div>
  );
}

export default function Import() {
  const [monitor, setMonitor] = useState(false);
  const [allowed, setAllowed] = useState(0);  // rows that may search automatically, one at a time
  const library = useQuery({ queryKey: ["series"], queryFn: () => api<SeriesSummary[]>("/series") });
  const scan = useQuery({ queryKey: ["import-folders"], queryFn: () => api<Scan>("/import/folders"), staleTime: Infinity });
  const rows = { ...scan, data: scan.data?.rows };
  const skipped = scan.data?.skipped;
  const others = Object.entries(skipped?.other_files ?? {});
  return (
    <>
      <div className="flex items-center gap-2">
        <h1 className="flex-1">Library import</h1>
        <Button disabled={rows.isFetching} onClick={() => rows.refetch()}>{rows.isFetching ? "Scanning…" : "Scan again"}</Button>
        <Button disabled={!rows.data?.length} onClick={() => setAllowed(1)}>Find matches for all</Button>
      </div>
      <p className="mt-1 text-sm text-muted">
        Comic files in the library folder that CorgArr does not manage yet. Match each folder to a series, preview, then
        import: files are moved and renamed into the series folder. Files that match nothing stay where they are.
      </p>
      <label className="mt-3 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={monitor} onChange={(e) => setMonitor(e.target.checked)} />
        Monitor imported series, so missing issues are searched for
      </label>
      <ErrorNote error={rows.error} />
      {!!skipped?.unreadable.length && (
        <div className="mt-3 rounded border border-error-fill bg-error-fill/15 px-3 py-2 text-sm text-error">
          <p>{skipped.unreadable.length} folder(s) could not be read, so their files are not listed. The app runs as user 1000 (PUID); it needs read access.</p>
          <ul className="mt-1 max-h-40 overflow-y-auto text-xs">
            {skipped.unreadable.map((u) => <li key={u.folder} className="break-all">{u.folder}: {u.error}</li>)}
          </ul>
        </div>
      )}
      {others.length > 0 && (
        <p className="mt-3 text-sm text-muted">
          Not comic archives, so not listed: {others.map(([ext, n]) => `${n} ${ext}`).join(", ")}.
          Folders of loose page images need packing into .cbz first.
        </p>
      )}
      {rows.data?.length === 0 && <div className="mt-4"><Empty>No comic archives are waiting for import.</Empty></div>}
      <div className="mt-4 divide-y divide-line rounded border border-line empty:hidden">
        {rows.data?.map((row, index) => (
          <ImportRow key={`${row.folder_id}|${row.key}`} row={row} monitor={monitor} search={index < allowed} library={library.data ?? []}
            onSettled={() => setAllowed((n) => (n > 0 && index === n - 1 ? n + 1 : n))} />
        ))}
      </div>
    </>
  );
}
