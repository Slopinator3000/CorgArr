import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, type SeriesDetail, type SeriesSummary } from "../api";
import { useUser } from "../main";
import { Badge, Button, Empty, ErrorNote, Loading, post, useAction } from "../ui";

type Summary = { id: number; name: string; entry_count: number; have_count: number };
type Entry = { id: number; position: number; title: string; linked: string | null; series_id: number | null; file: string | null; have: boolean };
type Detail = Summary & { entries: Entry[] };

/** Pick an issue or edition of the library to add as the next step. */
function AddFromLibrary({ collectionId }: { collectionId: number }) {
  const [seriesId, setSeriesId] = useState("");
  const [target, setTarget] = useState("");
  const all = useQuery({ queryKey: ["series"], queryFn: () => api<SeriesSummary[]>("/series") });
  const detail = useQuery({ queryKey: ["series", seriesId], queryFn: () => api<SeriesDetail>(`/series/${seriesId}`), enabled: !!seriesId });
  const add = useAction(
    () => post(`/collections/${collectionId}/entries`,
      target[0] === "e" ? { edition_id: Number(target.slice(1)) } : { issue_id: Number(target.slice(1)) }).then(() => setTarget("")),
    [["collection", String(collectionId)], ["collections"]],
  );
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2">
      <span className="text-sm text-muted">Add from library</span>
      <select value={seriesId} onChange={(e) => { setSeriesId(e.target.value); setTarget(""); }} aria-label="Series">
        <option value="">Series…</option>
        {all.data?.map((s) => <option key={s.id} value={s.id}>{s.title}{s.year ? ` (${s.year})` : ""}</option>)}
      </select>
      <select value={target} onChange={(e) => setTarget(e.target.value)} disabled={!detail.data} aria-label="Issue or edition">
        <option value="">Issue or edition…</option>
        {!!detail.data?.editions.length && (
          <optgroup label="Collected editions">
            {detail.data.editions.map((e) => <option key={`e${e.id}`} value={`e${e.id}`}>{e.title}</option>)}
          </optgroup>
        )}
        <optgroup label={detail.data?.kind === "manga" ? "Chapters" : "Issues"}>
          {detail.data?.issues.map((i) => <option key={`i${i.id}`} value={`i${i.id}`}>#{i.number}{i.title ? ` ${i.title}` : ""}</option>)}
        </optgroup>
      </select>
      <Button disabled={!target || add.isPending} onClick={() => add.mutate()}>Add</Button>
      <ErrorNote error={add.error} />
    </div>
  );
}

function EntryRow({ entry, last, admin, collectionId }: { entry: Entry; last: boolean; admin: boolean; collectionId: number }) {
  const keys = [["collection", String(collectionId)], ["collections"]];
  const [title, setTitle] = useState(entry.title);
  useEffect(() => setTitle(entry.title), [entry.title]);
  const patch = useAction((body: object) => api(`/collections/entries/${entry.id}`, { method: "PATCH", body }), keys);
  const remove = useAction(() => api(`/collections/entries/${entry.id}`, { method: "DELETE" }), keys);
  return (
    <tr>
      <td className="w-10 text-muted">{entry.position}</td>
      <td>
        {admin
          ? <input className="w-full" value={title} aria-label={`Title of step ${entry.position}`}
              onChange={(e) => setTitle(e.target.value)}
              onBlur={() => { if (title.trim() && title !== entry.title) patch.mutate({ title }); }} />
          : entry.title}
        <ErrorNote error={patch.error ?? remove.error} />
      </td>
      <td className="text-muted">
        {entry.linked && entry.series_id
          ? <Link className="hover:text-primary" to={`/series/${entry.series_id}`}>{entry.linked}</Link>
          : entry.file ? "Own file" : ""}
      </td>
      <td>{entry.have ? <Badge tone="good">On disk</Badge> : <Badge tone="muted">Missing</Badge>}</td>
      {admin && (
        <td className="whitespace-nowrap text-right">
          <Button disabled={entry.position === 1 || patch.isPending} aria-label={`Move step ${entry.position} up`}
            onClick={() => patch.mutate({ move: entry.position - 1 })}>↑</Button>{" "}
          <Button disabled={last || patch.isPending} aria-label={`Move step ${entry.position} down`}
            onClick={() => patch.mutate({ move: entry.position + 1 })}>↓</Button>{" "}
          <Button tone="danger" onClick={() => { if (confirm(`Take “${entry.title}” out of this collection? ${entry.file ? "Its file stays on disk." : "The issue stays in the library."}`)) remove.mutate(); }}>Remove</Button>
        </td>
      )}
    </tr>
  );
}

function CollectionDetail({ id, onGone }: { id: number; onGone: () => void }) {
  const admin = useUser().role === "admin";
  const detail = useQuery({ queryKey: ["collection", String(id)], queryFn: () => api<Detail>(`/collections/${id}`) });
  const [name, setName] = useState("");
  useEffect(() => { if (detail.data) setName(detail.data.name); }, [detail.data?.name]);
  const keys = [["collection", String(id)], ["collections"]];
  const rename = useAction(() => api(`/collections/${id}`, { method: "PATCH", body: { name } }), keys);
  const remove = useAction(() => api(`/collections/${id}`, { method: "DELETE" }).then(onGone), [["collections"]]);
  const c = detail.data;
  if (detail.error) return <ErrorNote error={detail.error} />;
  if (!c) return <Loading />;
  return (
    <section className="mt-6">
      <div className="flex flex-wrap items-center gap-2">
        {admin
          ? <input className="min-w-0 flex-1 basis-60 text-base font-medium" value={name} onChange={(e) => setName(e.target.value)} aria-label="Collection name" />
          : <h1 className="min-w-0 flex-1 break-words">{c.name}</h1>}
        {admin && name.trim() !== c.name && <Button disabled={!name.trim() || rename.isPending} onClick={() => rename.mutate()}>Rename</Button>}
        <a href={`/api/collections/${id}/cbl`} download title="A reading list file that Komga and Kavita can import"
          className="whitespace-nowrap rounded border border-line bg-hover px-3 py-1 text-sm font-medium hover:bg-line">Download reading list (.cbl)</a>
        {admin && (
          <Button tone="danger" onClick={() => {
            if (confirm(`Forget the collection "${c.name}"? Its files stay on disk.`)) remove.mutate();
          }}>Forget</Button>
        )}
      </div>
      <p className="mt-1 text-sm text-muted">{c.have_count} of {c.entry_count} steps on disk, in reading order.</p>
      <ErrorNote error={rename.error ?? remove.error} />
      {c.entries.length === 0
        ? <div className="mt-3"><Empty>No steps yet.{admin && " Add issues or editions from the library below."}</Empty></div>
        : (
          <table className="stack mt-3 w-full">
            <thead><tr><th>#</th><th>Title</th><th>Source</th><th>State</th>{admin && <th />}</tr></thead>
            <tbody>
              {c.entries.map((e, i) => <EntryRow key={e.id} entry={e} last={i === c.entries.length - 1} admin={admin} collectionId={id} />)}
            </tbody>
          </table>
        )}
      {admin && <AddFromLibrary collectionId={id} />}
    </section>
  );
}

export default function Collections() {
  const admin = useUser().role === "admin";
  const [open, setOpen] = useState<number | null>(null);
  const [name, setName] = useState("");
  const list = useQuery({ queryKey: ["collections"], queryFn: () => api<Summary[]>("/collections") });
  const create = useAction(
    () => post("/collections", { name }).then((c) => { setName(""); setOpen((c as Summary).id); }),
    [["collections"]],
  );
  return (
    <>
      <h1>Collections</h1>
      <p className="mt-1 text-sm text-muted">
        Reading orders that follow a story, an event or a writer across series, in story order rather than release order.
        A step is a file of its own or an issue or edition from the library.
      </p>
      {admin && (
        <form className="mt-3 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
          <input className="w-72" placeholder="New collection name" aria-label="New collection name" value={name} onChange={(e) => setName(e.target.value)} />
          <Button disabled={!name.trim() || create.isPending}>Create</Button>
          <span className="self-center text-sm text-muted">or <Link className="text-primary underline" to="/library/import">import a whole folder as a collection</Link></span>
        </form>
      )}
      <ErrorNote error={list.error ?? create.error} />
      {list.data?.length === 0 && <div className="mt-4"><Empty>No collections yet.{admin && " Give one a name above to start it."}</Empty></div>}
      {list.isLoading && <Loading />}
      <div className="mt-4 flex flex-wrap gap-2">
        {list.data?.map((c) => (
          <button key={c.id} onClick={() => setOpen(open === c.id ? null : c.id)} aria-pressed={open === c.id}
            className={`max-w-full rounded border px-3 py-2 text-left text-sm ${open === c.id ? "border-primary bg-hover" : "border-line bg-dark hover:bg-hover"}`}>
            <div className="break-words font-medium">{c.name}</div>
            <div className="text-xs text-muted">{c.have_count} / {c.entry_count} on disk</div>
          </button>
        ))}
      </div>
      {open !== null && list.data?.some((c) => c.id === open) && <CollectionDetail key={open} id={open} onGone={() => setOpen(null)} />}
    </>
  );
}
