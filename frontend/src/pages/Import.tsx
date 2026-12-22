import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, type SearchAnswer, type SearchResult, type SeriesSummary } from "../api";
import { Badge, Button, Empty, ErrorNote, Loading, post, useAction } from "../ui";
import { LibraryTabs } from "./Library";

type Row = {
  folder_id: string; folder: string; key: string; title: string; kind: "comic" | "manga"; year: number | null;
  file_count: number; sample: string[]; series_id: number | null; series: string | null;
};
type Result = {
  series_id: number; series: string;
  moved: { file: string; to: string; converted?: boolean }[]; skipped: { file: string; reason: string }[];
};
type Scan = { rows: Row[]; skipped: { unreadable: { folder: string; error: string }[]; other_files: Record<string, number> } };
/** What a metadata search for one row came back with. */
type Suggestion = { state: "searching" } | { state: "done"; results: SearchResult[]; errors: string[]; no_comics: boolean } | { state: "failed"; error: string };

const rowId = (row: Row) => `${row.folder_id}|${row.key}`;
const valueOf = (r: SearchResult) => (r.series_id ? `s${r.series_id}` : `${r.provider}|${r.provider_id}`);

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

function ImportRow({ row, monitor, library, suggestion, onFind, onDone }: {
  row: Row; monitor: boolean; library: SeriesSummary[]; suggestion: Suggestion | undefined;
  onFind: (title: string, kind: string) => void; onDone: (r: Result) => void;
}) {
  const [title, setTitle] = useState(row.title);
  const matched = library.find((s) => s.id === row.series_id);
  const [chosenKind, setKind] = useState<Row["kind"] | null>(null);
  const kind = chosenKind ?? matched?.kind ?? row.kind;
  const [picked, setPicked] = useState<string | null>(null);  // the user's own choice, if they made one
  const [asIssues, setAsIssues] = useState(false);
  const [plan, setPlan] = useState<Result | null>(null);

  const results = suggestion?.state === "done" ? suggestion.results : [];
  const searching = suggestion?.state === "searching";
  // Without a choice of the user's own: the library series of the same name, else the best search result.
  const choice = picked ?? (row.series_id ? `s${row.series_id}` : results[0] ? valueOf(results[0]) : "");

  const body = (dry_run: boolean) => ({
    folder_id: row.folder_id, key: row.key, monitor, dry_run, as_issues: asIssues,
    ...(choice.includes("|")
      ? { provider: choice.split("|")[0], provider_id: choice.split("|")[1] }
      : { series_id: Number(choice.slice(1)) }),
  });
  const preview = useAction(() => post("/import", body(true)).then((r) => setPlan(r as Result)), [["series"]]);
  const run = useAction(() => post("/import", body(false)).then((r) => { onDone(r as Result); setPlan(null); }),
    [["series"], ["import-folders"]]);

  const nothing = suggestion?.state === "done" && results.length === 0;
  const fresh = results.filter((r) => !r.series_id);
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
        <Button disabled={!title.trim() || searching} onClick={() => { setPicked(null); setPlan(null); onFind(title.trim(), kind); }}>
          {searching ? "Searching…" : "Find match"}
        </Button>
        <select className="min-w-0 flex-1 basis-64" value={choice} onChange={(e) => { setPicked(e.target.value); setPlan(null); }} aria-label="Series">
          <option value="">{searching ? "Searching…" : nothing ? "No match found" : "Choose a series…"}</option>
          {fresh.length > 0 && (
            <optgroup label="Found">
              {fresh.map((r) => (
                <option key={valueOf(r)} value={valueOf(r)}>
                  {[`${r.title}${r.year ? ` (${r.year})` : ""}`, r.publisher, r.issue_count != null && `${r.issue_count} issues`, r.provider]
                    .filter(Boolean).join(" · ")}
                </option>
              ))}
            </optgroup>
          )}
          {library.length > 0 && (
            <optgroup label="In library">
              {library.map((s) => <option key={s.id} value={`s${s.id}`}>{s.title}{s.year ? ` (${s.year})` : ""}</option>)}
            </optgroup>
          )}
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
      {suggestion?.state === "failed" && <ErrorNote error={new Error(suggestion.error)} />}
      {suggestion?.state === "done" && !choice && suggestion.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
      {nothing && suggestion?.state === "done" && suggestion.no_comics && !choice && (
        <p className="mt-2 text-sm text-warning">Comics cannot be matched yet: no comic source is set up. <Link className="text-primary underline" to="/settings#metadata">Add a ComicVine key</Link></p>
      )}
      {!picked && matched && <p className="mt-1 text-xs text-muted">Matched by name to a series in your library.</p>}
      <ErrorNote error={preview.error ?? run.error} />
      {plan && <FileList result={plan} done={false} />}
    </div>
  );
}

type Step = {
  file_id: string; file: string; position: number; title: string; series_id: number | null;
  linked: string | null; to: string | null; converted: boolean; note: string | null;
};
type CollectionPlan = { collection: string; steps: Step[] };

/** Offered above a folder's rows: import the whole folder, sub-folders included, as one collection. */
function FolderAsCollection({ row, fileCount, library, onDone }: { row: Row; fileCount: number; library: SeriesSummary[]; onDone: (r: CollectionPlan) => void }) {
  const [open, setOpen] = useState(false);
  const guess = (row.folder.split("/").pop() ?? "").replace(/_/g, " ").replace(/[([{][^)\]}]*[)\]}]/g, " ").replace(/\s+/g, " ").trim();
  const [name, setName] = useState(guess || row.folder);
  // The user's own choice per file: a library series id, or null for "keep in the collection".
  const [matches, setMatches] = useState<Record<string, number | null>>({});
  const [plan, setPlan] = useState<CollectionPlan | null>(null);
  const send = (dry_run: boolean, chosen = matches) =>
    post("/import/collection", { folder_id: row.folder_id, name, dry_run, matches: chosen }) as Promise<CollectionPlan>;
  const preview = useAction((chosen: Record<string, number | null> | void) => send(true, chosen ?? matches).then(setPlan));
  const run = useAction(() => send(false).then((r) => { onDone(r); setPlan(null); setOpen(false); }),
    [["import-folders"], ["collections"], ["series"]]);

  function choose(step: Step, value: string) {
    const next = { ...matches, [step.file_id]: value === "own" ? null : Number(value) };
    setMatches(next);
    preview.mutate(next);  // show where the file goes with the new choice
  }

  const shown = plan;
  const linked = shown?.steps.filter((s) => s.series_id).length ?? 0;
  const steps = shown && (
    <div className="mt-2 rounded border border-line bg-main p-3 text-sm">
      <p>
        Will import {shown.steps.length} step(s) into the collection “{shown.collection}”:
        {" "}{linked} linked to a library series, {shown.steps.length - linked} kept as the collection’s own files.
      </p>
      <div className="mt-2 max-h-96 overflow-y-auto">
        <table className="stack w-full">
          <thead><tr><th>#</th><th>File</th><th>Series match</th><th>Goes to</th></tr></thead>
          <tbody>
            {shown.steps.map((step) => (
              <tr key={step.file_id}>
                <td className="text-muted">{step.position}</td>
                <td className="break-all text-xs">{step.file.split("/").pop()}</td>
                <td>
                      <select className="max-w-56" value={step.series_id ?? "own"} disabled={preview.isPending}
                        onChange={(e) => choose(step, e.target.value)} aria-label={`Series for step ${step.position}`}>
                        <option value="own">Keep as the collection’s own file</option>
                        <optgroup label="In library">
                          {library.map((s) => <option key={s.id} value={s.id}>{s.title}{s.year ? ` (${s.year})` : ""}</option>)}
                        </optgroup>
                      </select>
                  {step.linked && <div className="text-xs text-success">{step.linked}</div>}
                </td>
                <td className="break-all text-xs">
                  {step.to}
                  {step.converted && <span className="text-queue"> (will be converted to CBZ)</span>}
                  {step.note && <div className="text-warning">{step.note}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );

  return (
    <div className="bg-dark/60 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="min-w-0 flex-1 break-all text-muted">
          <b className="text-ink">{row.folder}</b>: {fileCount} file(s) in separate rows below. A reading-order pack imports better as one collection.
        </span>
        {!open && <Button onClick={() => setOpen(true)}>Import folder as a collection</Button>}
      </div>
      {open && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <input className="min-w-0 flex-1 basis-64" value={name} onChange={(e) => { setName(e.target.value); setPlan(null); }} aria-label="Collection name" />
          {plan
            ? <Button tone="primary" disabled={run.isPending || preview.isPending || plan.steps.length === 0} onClick={() => run.mutate()}>
                {run.isPending ? "Importing…" : `Import ${plan.steps.length} step(s)`}
              </Button>
            : <Button disabled={!name.trim() || preview.isPending} onClick={() => preview.mutate()}>{preview.isPending ? "Checking…" : "Preview"}</Button>}
          <Button onClick={() => { setOpen(false); setPlan(null); setMatches({}); }}>Cancel</Button>
        </div>
      )}
      <ErrorNote error={preview.error ?? run.error} />
      {steps}
      {open && !plan && (
        <p className="mt-1 text-xs text-muted">
          Each file is matched twice: to its series, where it is filed as an issue like any import, and to its place in the
          reading order. A file that fits no library series stays in collections/{name || "…"}/ as the collection’s own.
          Add a series to the library first if you want its files filed there.
        </p>
      )}
    </div>
  );
}

export default function Import() {
  const [monitor, setMonitor] = useState(false);
  const [suggestions, setSuggestions] = useState<Record<string, Suggestion>>({});
  const [progress, setProgress] = useState<{ at: number; of: number } | null>(null);
  // What was imported on this visit. The folders themselves leave the list below.
  const [finished, setFinished] = useState<{ result?: Result; collection?: CollectionPlan }[]>([]);
  const stop = useRef(false);
  const library = useQuery({ queryKey: ["series"], queryFn: () => api<SeriesSummary[]>("/series") });
  const scan = useQuery({ queryKey: ["import-folders"], queryFn: () => api<Scan>("/import/folders"), staleTime: Infinity });
  const rows = scan.data?.rows;
  const skipped = scan.data?.skipped;
  const others = Object.entries(skipped?.other_files ?? {});

  /** Search the metadata sources for one row and keep the answer. */
  async function find(row: Row, title: string, kind: string) {
    const id = rowId(row);
    setSuggestions((s) => ({ ...s, [id]: { state: "searching" } }));
    try {
      const year = row.year ? `&year=${row.year}` : "";
      const found = await api<SearchAnswer>(
        `/import/suggest?kind=${kind}&title=${encodeURIComponent(title)}${year}`);
      setSuggestions((s) => ({ ...s, [id]: { state: "done", ...found } }));
    } catch (e) {
      setSuggestions((s) => ({ ...s, [id]: { state: "failed", error: (e as Error).message } }));
    }
  }

  /** Every row that has no match yet, one search at a time so the metadata source is not flooded. */
  async function findAll() {
    const todo = (rows ?? []).filter((row) => !row.series_id && suggestions[rowId(row)]?.state !== "done");
    stop.current = false;
    for (let i = 0; i < todo.length && !stop.current; i++) {
      setProgress({ at: i + 1, of: todo.length });
      await find(todo[i], todo[i].title, todo[i].kind);
    }
    setProgress(null);
  }

  return (
    <>
      <LibraryTabs />
      <div className="flex flex-wrap items-center gap-2">
        <Button disabled={scan.isFetching || !!progress} onClick={() => { setSuggestions({}); scan.refetch(); }}>
          {scan.isFetching ? "Scanning…" : "Scan again"}
        </Button>
        {progress
          ? <Button onClick={() => { stop.current = true; }}>Stop ({progress.at} of {progress.of})</Button>
          : <Button disabled={!rows?.length} onClick={findAll}>Find matches for all</Button>}
      </div>
      <p className="mt-1 text-sm text-muted">
        Files in the library folder that CorgArr does not manage yet. Match each folder to a series, preview, then
        import: files are moved and renamed into the series folder. Files that match nothing stay where they are.
      </p>
      <label className="mt-3 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={monitor} onChange={(e) => setMonitor(e.target.checked)} />
        Also look for the issues that are missing from the series I import
      </label>
      <ErrorNote error={scan.error} />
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
      {finished.map(({ result, collection }, i) => (
        <div key={finished.length - i} role="status" className="mt-3 rounded border border-line px-3 py-2 text-sm">
          <Badge tone="good">Imported</Badge>{" "}
          {result && <><Link className="text-primary hover:underline" to={`/series/${result.series_id}`}>{result.series}</Link><FileList result={result} done /></>}
          {collection && <>{collection.steps.length} step(s) into <Link className="text-primary hover:underline" to="/collections">{collection.collection}</Link>, {collection.steps.filter((x) => x.linked).length} linked to a library series</>}
        </div>
      ))}
      {scan.isLoading && <Loading>Reading the library folder…</Loading>}
      {rows?.length === 0 && <div className="mt-4"><Empty>Every comic file in the library folder is managed. Put folders with comics in the library folder and press Scan again.</Empty></div>}
      <div className="mt-4 divide-y divide-line rounded border border-line empty:hidden">
        {rows?.map((row, index) => {
          const sameFolder = rows.filter((r) => r.folder_id === row.folder_id);
          const first = index === 0 || rows[index - 1].folder_id !== row.folder_id;
          return (
            <div key={rowId(row)} className="divide-y divide-line">
              {first && sameFolder.length > 1 && row.folder !== "." && (
                <FolderAsCollection onDone={(r) => setFinished((f) => [{ collection: r }, ...f])} row={row} library={library.data ?? []} fileCount={sameFolder.reduce((n, r) => n + r.file_count, 0)} />
              )}
              <ImportRow onDone={(r) => setFinished((f) => [{ result: r }, ...f])} row={row} monitor={monitor} library={library.data ?? []}
                suggestion={suggestions[rowId(row)]} onFind={(title, kind) => find(row, title, kind)} />
            </div>
          );
        })}
      </div>
    </>
  );
}
