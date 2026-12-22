import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, FORMAT_LABEL, REQUEST_STATUS, STATUS, units, type Edition, type Issue, type OwnRequest, type Profile, type SeriesDetail } from "../api";
import { useUser } from "../main";
import { Badge, Button, Dialog, Empty, ErrorNote, Loading, post, useAction } from "../ui";
import ReleasePicker, { searchSummary, type SearchResultCounts } from "./Releases";
import SuwayomiTab from "./SuwayomiTab";

const isNumber = (text: string) => text.trim() !== "" && Number.isFinite(Number(text));

function EditionForm({ series }: { series: SeriesDetail }) {
  const manga = series.kind === "manga";
  const blank = { format: manga ? "volume" : "tpb", title: "", number: "", version: "", first: "", last: "" };
  const [form, setForm] = useState(blank);
  const set = (key: keyof typeof blank) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });
  const create = useAction(
    () => post(`/series/${series.id}/editions`, {
      format: form.format, title: form.title, number: form.number || null, version: form.version || null,
      first_issue: form.first ? Number(form.first) : null, last_issue: form.last ? Number(form.last) : null,
    }).then(() => setForm(blank)),
    [["series", String(series.id)]],
  );
  const unit = manga ? "chapter" : "issue";
  return (
    <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
      <select value={form.format} onChange={set("format")} aria-label="Format">
        {["tpb", "volume", "hardcover", "omnibus"].map((f) => <option key={f} value={f}>{FORMAT_LABEL[f]}</option>)}
      </select>
      <input className="w-48" placeholder="Title" aria-label="Title" value={form.title} onChange={set("title")} />
      <input className="w-20" placeholder="Number" aria-label="Number" value={form.number} onChange={set("number")} />
      <input className="w-36" placeholder="Version, e.g. 2-in-1" aria-label="Version, e.g. 2-in-1" value={form.version} onChange={set("version")} />
      <input className="w-28" placeholder={`First ${unit}`} aria-label={`First ${unit}`} value={form.first} onChange={set("first")} inputMode="decimal" />
      <input className="w-28" placeholder={`Last ${unit}`} aria-label={`Last ${unit}`} value={form.last} onChange={set("last")} inputMode="decimal" />
      <Button disabled={!form.title || create.isPending || (form.first || form.last ? !isNumber(form.first) || !isNumber(form.last) : false)}>Add edition</Button>
      {(!!form.first !== !!form.last) && <span className="self-center text-xs text-muted">Give both the first and the last {unit}.</span>}
      <ErrorNote error={create.error} />
    </form>
  );
}

/** Last chapter of each single volume as far as it is known, for the box below. */
function knownEnds(series: SeriesDetail): number[] {
  const number = new Map(series.issues.map((i) => [i.id, Number(i.number)]));
  const ends: number[] = [];
  for (let n = 1; ; n++) {
    const volume = series.editions.find((e) => e.format === "volume" && !e.version && e.number === String(n));
    if (!volume?.issue_ids.length) return ends;
    ends.push(Math.max(...volume.issue_ids.map((id) => number.get(id) ?? 0)));
  }
}

/** All volume contents in one go: the last chapter of each volume, in order. */
function VolumeContents({ series }: { series: SeriesDetail }) {
  const known = knownEnds(series).join(", ");
  const [text, setText] = useState(known);
  const [open, setOpen] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const ends = text.split(/[\s,;]+/).filter(Boolean).map(Number);
  const bad = ends.some((n) => Number.isNaN(n)) || ends.some((n, i) => i > 0 && n <= ends[i - 1]);
  const highest = Math.max(0, ...series.issues.map((i) => Number(i.number)).filter((n) => !Number.isNaN(n)));
  const beyond = ends.some((n) => n > highest);
  const save = useAction(
    () => post(`/series/${series.id}/editions/contents`, { last_chapters: ends })
      .then(() => { setOpen(false); setSaid(`Contents set for ${ends.length} volume(s).`); }),
    [["series", String(series.id)], ["wanted"]],
  );
  const unset = series.editions.filter((e) => e.issue_ids.length === 0).length;
  const first = Math.min(...series.issues.map((i) => Number(i.number)).filter((n) => !Number.isNaN(n)), 1);
  return (
    <div className="mb-3 rounded border border-line bg-dark/60 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1 basis-64 text-muted">
          {unset
            ? `${unset} edition(s) have no contents yet, so CorgArr cannot use them. Refreshing the metadata fills them in where MangaDex knows the volumes; otherwise set them here.`
            : series.editions.length ? "Every edition has its contents." : "Set what each volume holds, and the volumes are added."}
        </span>
        <Button aria-expanded={open} onClick={() => { setOpen(!open); setText(known); setSaid(null); }}>{open ? "Cancel" : "Set all volumes at once"}</Button>
      </div>
      {said && <p role="status" className="mt-2 text-success">{said}</p>}
      {open && (
        <form className="mt-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <label className="block">
            The last chapter of volume 1, 2, 3 and so on, separated by commas
            <textarea className="mt-1 block w-full" rows={2} placeholder="5, 16, 21" value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          {bad ? <p className="mt-1 text-error">Each number must be higher than the one before.</p>
            : beyond ? <p className="mt-1 text-error">The last known chapter is {highest}.</p> : ends.length > 0 && (
            <p className="mt-1 text-xs text-muted">
              This means: {ends.map((end, i) => `vol. ${i + 1} is ${i ? ends[i - 1] + 1 : first} to ${end}`).join(", ")}.
            </p>
          )}
          <p className="mt-2">
            2-in-1 books get their contents from these.{" "}
            {series.monitored && series.profile.upgrade && "Volumes in loaded packs may then download and replace single chapters."}
          </p>
          <Button className="mt-2" tone="primary" disabled={!ends.length || bad || beyond || save.isPending}>{save.isPending ? "Setting…" : `Set ${ends.length || ""} volume(s)`}</Button>
        </form>
      )}
      <ErrorNote error={save.error} />
    </div>
  );
}

/** The switches that decide what CorgArr looks for in this series. */
function Monitoring({ series, onClose }: { series: SeriesDetail; onClose: () => void }) {
  const [on, setOn] = useState(series.monitored);
  const [fresh, setFresh] = useState(series.monitored ? series.monitor_new : true);
  const [set, setSet] = useState<"" | "all" | "missing" | "none">("");
  const unit = units(series.kind);
  const ticked = series.issues.filter((i) => i.monitored).length;
  const after = set === "all" ? series.issues.length : set === "none" ? 0 : set === "missing" ? series.issues.filter((i) => !i.have).length : ticked;
  const wanted = set === "none" ? 0 : series.issues.filter((i) => !i.have && (set || i.monitored)).length;
  const save = useAction(
    () => api(`/series/${series.id}`, { method: "PATCH", body: { monitored: on, ...(on && { monitor_new: fresh }), ...(set && { set_issues: set }) } }).then(onClose),
    [["series", String(series.id)], ["series"], ["wanted"]],
  );
  return (
    <Dialog title={`Monitoring: ${series.title}`} onClose={onClose}>
      <form className="space-y-3 text-sm" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={on} onChange={(e) => setOn(e.target.checked)} />
          <span>Monitor this series<span className="block text-xs text-muted">When off, nothing is looked for. The ticks of its {unit} are kept.</span></span></label>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-0.5" checked={fresh} disabled={!on} onChange={(e) => setFresh(e.target.checked)} />
          <span>Monitor new {unit}<span className="block text-xs text-muted">{unit[0].toUpperCase() + unit.slice(1)} that come out later get a tick by themselves.</span></span></label>
        <label className="flex flex-wrap items-center gap-2">Ticks of the {series.issues.length} known {unit}
          <select value={set} onChange={(e) => setSet(e.target.value as typeof set)}>
            <option value="">Leave as they are ({ticked})</option>
            <option value="all">Tick all</option>
            <option value="missing">Tick only missing ones</option>
            <option value="none">Tick none</option>
          </select>
        </label>
        <p className="rounded border border-line bg-dark/60 px-3 py-2">
          {on ? `After saving, ${after} of ${series.issues.length} ${unit} are ticked, and CorgArr looks for the ${wanted} that are missing.`
            : `After saving, nothing is looked for in this series.`}
          {set && after !== ticked && ` This changes the ticks you have now (${ticked}).`}
        </p>
        <ErrorNote error={save.error} />
        <Button tone="primary" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save"}</Button>
      </form>
    </Dialog>
  );
}

/** Still waiting or being worked on. After a denial, or once it was available, one can ask again. */
const isOpen = (r: OwnRequest) => r.status === "pending" || r.status === "approved";

function EditionRow({ edition, series, admin }: { edition: Edition; series: SeriesDetail; admin: boolean }) {
  const keys = [["series", String(series.id)]];
  const inside = series.issues.filter((i) => edition.issue_ids.includes(i.id));
  const [first, setFirst] = useState(inside[0]?.number ?? "");
  const [last, setLast] = useState(inside[inside.length - 1]?.number ?? "");
  const save = useAction(() => api(`/editions/${edition.id}`, {
    method: "PUT",
    body: { format: edition.format, title: edition.title, number: edition.number, first_issue: Number(first), last_issue: Number(last) },
  }), keys);
  const remove = useAction(() => api(`/editions/${edition.id}`, { method: "DELETE" }), keys);
  // A single issue that was filed as a collected edition by mistake can be put right in one step.
  const toIssue = useAction(() => post(`/editions/${edition.id}/to-issue`), [...keys, ["series"]]);
  const isIssue = !!edition.number && series.issues.some((i) => Number(i.number) === Number(edition.number));
  const request = useAction(() => post("/requests", { series_id: series.id, edition_id: edition.id }), [...keys, ["requests"]]);
  const open = series.requests.find((r) => isOpen(r) && (r.edition_id === edition.id || (!r.edition_id && !r.issue_id)));
  const asked = open ?? series.requests.find((r) => r.edition_id === edition.id && r.status === "denied");
  return (
    <tr>
      <td>{edition.title}</td>
      <td>{FORMAT_LABEL[edition.format]}{edition.version && <> <Badge tone="muted">{edition.version}</Badge></>}</td>
      <td>
        {admin ? (
          <span className="flex items-center gap-1">
            <input className="w-16" value={first} onChange={(e) => setFirst(e.target.value)} aria-label="First" />
            to
            <input className="w-16" value={last} onChange={(e) => setLast(e.target.value)} aria-label="Last" />
            <Button disabled={!isNumber(first) || !isNumber(last) || save.isPending} onClick={() => save.mutate()}>Set</Button>
          </span>
        ) : inside.length ? `${inside[0].number} to ${inside[inside.length - 1].number}` : ""}
        {inside.length === 0 && <span className="text-xs text-muted">{admin ? "Contents not set" : "Not known yet, so it cannot be requested"}</span>}
        <ErrorNote error={save.error ?? remove.error ?? request.error ?? toIssue.error} />
      </td>
      <td>{edition.have ? <Badge tone="good">On disk</Badge> : <Badge tone="muted">Missing</Badge>}
        {!admin && !edition.have && asked && <> <Badge tone={REQUEST_STATUS[asked.status].tone}>{REQUEST_STATUS[asked.status].label}</Badge></>}
        {admin && !edition.have && edition.in_pack && <div className="mt-1 text-xs text-muted">In a loaded pack</div>}
      </td>
      <td className="text-right">
        {!admin && !edition.have && inside.length > 0 && !open && <Button disabled={request.isPending} onClick={() => request.mutate()}>Request</Button>}{" "}
        {admin && edition.have && isIssue && (
          <Button disabled={toIssue.isPending} title="The file is renamed to the issue's name and this edition is removed"
            onClick={() => toIssue.mutate()}>It is issue {edition.number}</Button>
        )}{" "}
        {admin && !edition.have && <Button tone="danger" onClick={() => { if (confirm(`Delete “${edition.title}” from this series?${inside.length ? " Its contents are lost, and requests for it are removed." : ""}`)) remove.mutate(); }}>Delete</Button>}
      </td>
    </tr>
  );
}

export default function Series() {
  const { id } = useParams();
  const navigate = useNavigate();
  const admin = useUser().role === "admin";
  const keys = [["series", id!], ["series"]];
  const series = useQuery({
    queryKey: ["series", id], queryFn: () => api<SeriesDetail>(`/series/${id}`),
    refetchInterval: (q) => (q.state.data?.link?.looking ? 3000 : q.state.data?.issues.some((i) => i.downloading) ? 5000 : 15000),
  });
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: () => api<Profile[]>("/profiles") });
  const patch = useAction((body: object) => api(`/series/${id}`, { method: "PATCH", body }), keys);
  const refresh = useAction(() => post(`/series/${id}/refresh`).then((r) => {
    const n = (r as { new_issues: number }).new_issues;
    setRefreshed(n ? `Metadata refreshed: ${n} new.` : "Metadata refreshed: nothing new.");
  }), keys);
  const monitor = useAction((v: { ids: number[]; on: boolean }) => post("/issues/monitor", { issue_ids: v.ids, monitored: v.on }), keys);
  const request = useAction((body: object) => post("/requests", body), [...keys, ["requests"], ["discover"], ["discover-search"]]);
  const [removing, setRemoving] = useState<null | "keep" | "recycle" | "delete">(null);  // the open removal choice
  const remove = useAction(() => api(`/series/${id}?files=${removing ?? "keep"}`, { method: "DELETE" }).then(() => navigate("/library")),
    [["series"], ["wanted"], ["queue"], ["discover"], ["discover-search"], ["requests"], ["notices"], ["collections"]]);
  const [tab, setTab] = useState<"issues" | "editions">("issues");
  const [picking, setPicking] = useState<"series" | { id: number; number: string } | null>(null);  // the open torrent search
  const [linking, setLinking] = useState(false);  // the open Suwayomi dialog
  const [found, setFound] = useState<{ text: string; issue?: number } | null>(null);
  const [monitoring, setMonitoring] = useState(false);
  const [only, setOnly] = useState<"all" | "missing" | "ticked">("all");
  const [refreshed, setRefreshed] = useState("");
  const [searching, setSearching] = useState<number | "series" | null>(null);
  const search = useAction(
    (issueId: number | void) => {
      setSearching(issueId ?? "series");
      return post(issueId ? `/issues/${issueId}/search` : `/series/${id}/search`)
        .then((r) => setFound({ text: searchSummary(r as SearchResultCounts), ...(issueId && { issue: issueId }) }))
        .finally(() => setSearching(null));
    },
    [...keys, ["queue"], ["wanted"]],
  );

  const s = series.data;
  if (!s && series.error) return <ErrorNote error={series.error} />;
  if (!s) return <Loading />;
  const unit = s.kind === "manga" ? "Chapter" : "Issue";
  const wholes = s.requests.filter((r) => !r.issue_id && !r.edition_id);
  const whole = wholes.find(isOpen) ?? wholes.find((r) => r.status === "denied");
  const gaps = s.issues.filter((i) => !i.have);
  const looking = s.monitored && gaps.every((i) => i.monitored);  // an admin has CorgArr look for all of it
  const shown = s.issues.filter((i) => only === "all" || (only === "missing" ? !i.have : i.monitored));
  // An approved request says something about an issue only while that issue is looked for.
  const asked = (i: Issue) => s.requests.filter((r) => r.issue_id === i.id || r === whole)
    .find((r) => r.status === "pending" || (r.status === "approved" && s.monitored && i.monitored))
    ?? s.requests.find((r) => r.issue_id === i.id && r.status === "denied");
  const titles = s.issues.some((i) => i.title), dates = s.issues.some((i) => i.release_date);

  return (
    <>
      <div className="flex gap-4">
        {s.cover_url && <img src={s.cover_url} alt="" className="h-48 rounded max-sm:h-28" />}
        <div className="min-w-0 flex-1">
          <h1>{s.title} {s.year && <span className="font-normal text-muted">({s.year})</span>}</h1>
          <p className="text-sm text-muted">
            {[s.publisher, `${s.have_count} of ${s.issue_count} on disk`, `Profile: ${s.profile.name}`].filter(Boolean).join(" · ")}
          </p>
          <p className="mt-2 line-clamp-4 text-sm text-ink/85">{s.description}</p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {admin ? (
              <>
                <Button tone={s.monitored ? "plain" : "primary"} onClick={() => setMonitoring(true)}>
                  {s.monitored ? "Monitored" : "Not monitored"}…
                </Button>
                <select value={s.profile.id} onChange={(e) => {
                  const next = profiles.data?.find((p) => p.id === Number(e.target.value));
                  if (!next) return;
                  if (!s.have_count || !next.upgrade || confirm(`Use “${next.name}” for ${s.title}?\n\nBetter formats may replace the files of up to ${s.have_count} ${units(s.kind, s.have_count)} on disk.`)) patch.mutate({ profile_id: next.id });
                }} aria-label="Format profile">
                  {profiles.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
                <Button disabled={searching !== null} title="CorgArr chooses and downloads the best release for every ticked issue that is missing"
                  onClick={() => search.mutate()}>{searching === "series" ? "Searching…" : "Search automatically"}</Button>
                <Button title="See every release and choose yourself" onClick={() => setPicking("series")}>Choose a release</Button>
                <Button title="Link this series to a Suwayomi source, or download from the linked one" onClick={() => setLinking(true)}>
                  {s.suwayomi_manga_id ? "Suwayomi source" : s.link?.looking ? "Looking on the sources…"
                    : s.link?.state === "unsure" ? `Choose the source (${s.link.options.length} found)` : "Link a Suwayomi source"}
                </Button>
                <Button disabled={refresh.isPending} onClick={() => refresh.mutate()}>{refresh.isPending ? "Refreshing…" : "Refresh metadata"}</Button>
                <Button tone="danger" onClick={() => setRemoving(removing ? null : "keep")}>Remove</Button>
              </>
            ) : (
              <>
                {whole && <><span>Your request:</span> <Badge tone={REQUEST_STATUS[whole.status].tone}>{REQUEST_STATUS[whole.status].label}</Badge></>}
                {s.issue_count > 0 && !gaps.length ? <Badge tone="good">Available</Badge>
                  : whole && isOpen(whole) && (whole.status === "pending" || looking) ? null
                    : looking ? <Badge tone={STATUS.looking.tone}>{STATUS.looking.label}</Badge>
                      : <Button tone="primary" disabled={request.isPending} onClick={() => request.mutate({ series_id: s.id })}>
                          {whole ? "Ask again" : "Request the whole series"}</Button>}
              </>
            )}
          </div>
          <ErrorNote error={series.error ?? patch.error ?? refresh.error ?? monitor.error ?? request.error ?? remove.error ?? search.error} />
          {found && !("issue" in found) && <p role="status" className="mt-2 text-sm text-muted">{found.text}</p>}
          {refresh.isSuccess && <p role="status" className="mt-2 text-sm text-muted">{refreshed}</p>}
          {admin && removing && (
            <div className="mt-3 max-w-xl rounded border border-error-fill bg-error-fill/10 p-3 text-sm">
              <p className="font-medium">Remove “{s.title}” from CorgArr?</p>
              <p className="mt-1 text-muted">Its {s.file_count} file(s) in the library:</p>
              {([
                ["keep", "Keep them where they are"],
                ["recycle", "Move them to the library’s .recycle folder"],
                ["delete", "Delete them permanently. This cannot be undone."],
              ] as const).map(([value, label]) => (
                <label key={value} className="mt-1 flex items-center gap-2">
                  <input type="radio" name="remove-files" checked={removing === value} onChange={() => setRemoving(value)} />
                  <span className={value === "delete" ? "text-error" : ""}>{label}</span>
                </label>
              ))}
              <p className="mt-2 text-xs text-muted">Running downloads for it stop. Its requests and its steps in collections are removed as well.</p>
              <div className="mt-3 flex gap-2">
                <Button tone="danger" disabled={remove.isPending} onClick={() => remove.mutate()}>
                  {remove.isPending ? "Removing…" : removing === "delete" ? "Remove series and delete files" : "Remove series"}
                </Button>
                <Button onClick={() => setRemoving(null)}>Cancel</Button>
              </div>
            </div>
          )}
          {request.isSuccess && <p className="mt-2 text-sm text-success">Request sent.</p>}
        </div>
      </div>

      {monitoring && <Monitoring series={s} onClose={() => setMonitoring(false)} />}
      {picking && (
        <Dialog wide title={`Choose a release: ${s.title}${picking === "series" ? "" : ` #${picking.number}`}`} onClose={() => setPicking(null)}>
          <ReleasePicker key={picking === "series" ? "series" : picking.id} seriesId={s.id} issue={picking === "series" ? undefined : picking}
            onClose={picking === "series" ? undefined : () => setPicking("series")} />
        </Dialog>
      )}
      {linking && (
        <Dialog wide title={`Suwayomi source: ${s.title}`} onClose={() => setLinking(false)}><SuwayomiTab series={s} /></Dialog>
      )}

      <div role="tablist" className="mt-5 flex flex-wrap gap-x-1 border-b border-line">
        {([["issues", `${unit}s (${s.issues.length})`], ["editions", `Collected editions (${s.editions.length})`]] as const).map(([key, label]) => (
          <button key={key} role="tab" aria-selected={tab === key} onClick={() => setTab(key)}
            className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm ${tab === key ? "border-brand text-brand" : "border-transparent text-muted hover:text-ink"}`}>
            {label}
          </button>
        ))}
      </div>

      {tab === "editions" && (<div className="pt-3">
      {admin && s.kind === "manga" && <VolumeContents series={s} />}
      {s.editions.length === 0
        ? <Empty>No collected editions are known yet.{admin && " They appear when a loaded pack holds one, or add one below."}</Empty>
        : (
          <table className="stack w-full">
            <thead><tr><th>Title</th><th>Format</th><th>Contains</th><th>State</th><th /></tr></thead>
            <tbody>{s.editions.map((e) => <EditionRow key={`${e.id}|${e.issue_ids.join()}`} edition={e} series={s} admin={admin} />)}</tbody>
          </table>
        )}
      {admin && <EditionForm series={s} />}
      </div>)}

      {tab === "issues" && (<div className="pt-3">
      {s.issues.length === 0
        ? <Empty>The metadata source lists no {unit.toLowerCase()}s for this series.</Empty>
        : (
          <>
          <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
            <label className="flex items-center gap-2">Show
              <select value={only} onChange={(e) => setOnly(e.target.value as typeof only)}>
                <option value="all">all {s.issues.length}</option>
                <option value="missing">missing ({s.issues.filter((i) => !i.have).length})</option>
                {admin && <option value="ticked">ticked ({s.issues.filter((i) => i.monitored).length})</option>}
              </select>
            </label>
            {admin && !s.monitored && s.issues.some((i) => i.monitored) && <span className="text-warning">This series is not monitored, so its ticks do nothing now.</span>}
          </div>
          {shown.length === 0 && <Empty>None.</Empty>}
          <table className="stack w-full">
            <thead><tr><th>{unit}</th>{titles && <th>Title</th>}{dates && <th>Released</th>}<th>State</th><th>{admin ? "Wanted" : ""}</th>{admin && <th>Search</th>}</tr></thead>
            <tbody>
              {shown.map((i) => (
                <tr key={i.id}>
                  <td className="font-medium">#{i.number}</td>
                  {titles && <td className="text-ink/85">{i.title}</td>}
                  {dates && <td className="whitespace-nowrap text-muted">{i.release_date}</td>}
                  <td>
                    {i.have ? <Badge tone="good">{FORMAT_LABEL[i.have] ?? i.have}</Badge> : <Badge tone="muted">Missing</Badge>}
                    {i.downloading && <> <Badge tone="busy">{i.have ? "Upgrading" : "Downloading"}</Badge></>}
                    {found?.issue === i.id && <div role="status" className="mt-1 text-xs text-muted">{found.text}</div>}
                  </td>
                  <td>
                    {admin
                      ? <label className="flex items-center gap-2"><input type="checkbox" checked={i.monitored} aria-label={`Want ${i.number}`}
                          onChange={(e) => monitor.mutate({ ids: [i.id], on: e.target.checked })} /><span className="sm:hidden">Wanted</span></label>
                      : !i.have && (
                        <span className="flex flex-wrap items-center gap-2">
                          {asked(i) && <Badge tone={REQUEST_STATUS[asked(i)!.status].tone}>{REQUEST_STATUS[asked(i)!.status].label}</Badge>}
                          {!(asked(i) && isOpen(asked(i)!)) && (s.monitored && i.monitored
                            ? <Badge tone={STATUS.looking.tone}>{STATUS.looking.label}</Badge>
                            : <Button disabled={request.isPending} onClick={() => request.mutate({ series_id: s.id, issue_id: i.id })}>Request</Button>)}
                        </span>)}
                  </td>
                  {admin && (
                    <td className="whitespace-nowrap">
                      <Button disabled={searching !== null} title={`CorgArr chooses and downloads the best release for ${unit.toLowerCase()} ${i.number}`}
                        aria-label={`Search automatically for ${i.number}`} onClick={() => search.mutate(i.id)}>
                        {searching === i.id ? "Searching…" : "Automatic"}
                      </Button>{" "}
                      <Button title={`See every release for ${unit.toLowerCase()} ${i.number} and choose yourself`} aria-label={`Choose a release for ${i.number}`}
                        onClick={() => { setPicking({ id: i.id, number: i.number }); }}>
                        Choose
                      </Button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          </>
        )}
      </div>)}
    </>
  );
}
