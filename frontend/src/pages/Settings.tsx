import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, FORMAT_LABEL, type Profile, type User } from "../api";
import { Badge, Button, Empty, ErrorNote, post, useAction } from "../ui";
import type { Source } from "./SuwayomiTab";

const FIELDS: { key: string; label: string; hint?: string; secret?: boolean; toggle?: boolean; group: string }[] = [
  { group: "qBittorrent", key: "qbit_url", label: "Web UI address", hint: "For example http://gluetun:8080. CorgArr only calls the Web API; qBittorrent does all transfers." },
  { group: "qBittorrent", key: "qbit_username", label: "Username" },
  { group: "qBittorrent", key: "qbit_password", label: "Password", secret: true },
  { group: "qBittorrent", key: "qbit_category", label: "Category for packs" },
  { group: "qBittorrent", key: "qbit_path_map", label: "Path mapping", hint: "qBittorrent path=>CorgArr path, for example /data/torrents=>/downloads. Separate several with ;" },
  { group: "Metadata", key: "comicvine_api_key", label: "ComicVine API key", secret: true },
  { group: "Metadata", key: "metron_username", label: "Metron username" },
  { group: "Metadata", key: "metron_password", label: "Metron password", secret: true },
  { group: "Suwayomi", key: "suwayomi_url", label: "Server address", hint: "The built-in server is at http://127.0.0.1:4567." },
  { group: "FlareSolverr", key: "flaresolverr_enabled", label: "Use FlareSolverr, so Suwayomi can reach sources behind Cloudflare's bot check", toggle: true },
  { group: "FlareSolverr", key: "flaresolverr_url", label: "FlareSolverr address", hint: "For example http://flaresolverr:8191. Run your own FlareSolverr; CorgArr does not include one." },
  { group: "FlareSolverr", key: "flaresolverr_timeout", label: "Timeout (seconds)" },
  { group: "Downloads", key: "indexer_auto_search", label: "Search the indexers for packs when a monitored issue is in no loaded pack", toggle: true },
  { group: "Requests", key: "auto_approve", label: "Approve user requests automatically", toggle: true },
  { group: "Files", key: "convert_to_cbz", label: "Convert CBR, CB7, CBT, RAR, 7z and ZIP files to verified CBZ when they enter the library", toggle: true },
  { group: "Files", key: "recycle_superseded", label: "Move single issues to .recycle when a collected edition replaces them", toggle: true },
];

/** One tab's settings: only its own fields are loaded into the form and saved. */
function SettingsForm({ groups, test }: { groups: string[]; test?: "qbittorrent" | "suwayomi" }) {
  const fields = FIELDS.filter((f) => groups.includes(f.group));
  const saved = useQuery({ queryKey: ["settings"], queryFn: () => api<Record<string, string>>("/settings") });
  const [form, setForm] = useState<Record<string, string>>({});
  useEffect(() => {
    if (saved.data) setForm(Object.fromEntries(fields.map((f) => [f.key, saved.data[f.key] ?? ""])));
  }, [saved.data]);
  const save = useAction(() => api("/settings", { method: "PUT", body: form }), [["settings"]]);
  const check = useAction(() => api<Record<string, string>>("/settings/test"));
  const results = test ? Object.entries((check.data as Record<string, string> | undefined) ?? {}).filter(([k]) => k === test || k.startsWith("flaresolverr")) : [];
  return (
    <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      {groups.map((group) => (
        <fieldset key={group}>
          {groups.length > 1 && <h2>{group}</h2>}
          <div className="grid max-w-3xl gap-4 sm:grid-cols-2">
            {fields.filter((f) => f.group === group).map((f) => f.toggle ? (
              <label key={f.key} className="flex items-start gap-2 text-sm sm:col-span-2">
                <input type="checkbox" className="mt-0.5" checked={form[f.key] === "true"}
                  onChange={(e) => setForm({ ...form, [f.key]: String(e.target.checked) })} />
                {f.label}
              </label>
            ) : (
              <label key={f.key} className={`flex flex-col gap-1 text-sm ${f.hint ? "sm:col-span-2" : ""}`}>
                {f.label}
                <input type={f.secret ? "password" : "text"} value={form[f.key] ?? ""} autoComplete="off"
                  onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
                {f.hint && <span className="text-xs text-muted">{f.hint}</span>}
              </label>
            ))}
          </div>
        </fieldset>
      ))}
      <div className="mt-5 flex flex-wrap items-center gap-2">
        <Button tone="primary" disabled={save.isPending}>Save</Button>
        {test && <Button type="button" disabled={check.isPending} onClick={() => check.mutate()}>{check.isPending ? "Testing…" : "Test connection"}</Button>}
        {save.isSuccess && <span className="text-sm text-success">Saved.</span>}
      </div>
      {results.length > 0 && (
        <ul className="mt-2 text-sm">
          {results.map(([name, value]) => (
            <li key={name}><span className="text-muted">{name}:</span>{" "}
              <span className={/^(OK|enabled)/.test(value) ? "text-success" : "text-error"}>{value}</span></li>
          ))}
        </ul>
      )}
      <ErrorNote error={saved.error ?? save.error ?? check.error} />
    </form>
  );
}

function ProfileEditor({ profile }: { profile: Profile }) {
  const [draft, setDraft] = useState(profile);
  const save = useAction(() => api(`/profiles/${profile.id}`, { method: "PUT", body: draft }), [["profiles"], ["series"]]);
  function move(index: number, by: number) {
    const ranking = [...draft.ranking];
    [ranking[index], ranking[index + by]] = [ranking[index + by], ranking[index]];
    setDraft({ ...draft, ranking });
  }
  return (
    <div className="rounded border border-line p-3">
      <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} aria-label="Profile name" />
      <p className="mt-3 text-xs text-muted">Format order, best first. A better format replaces a worse one.</p>
      <ol className="mt-1">
        {[...draft.ranking].reverse().map((format) => {
          const index = draft.ranking.indexOf(format);
          return (
            <li key={format} className="flex items-center gap-2 border-t border-line py-1 text-sm">
              <span className="flex-1">{FORMAT_LABEL[format]}</span>
              {format === draft.cutoff && <Badge tone="good">Stop upgrading here</Badge>}
              <Button type="button" disabled={index === draft.ranking.length - 1} onClick={() => move(index, 1)} aria-label={`Move ${format} up`}>↑</Button>
              <Button type="button" disabled={index === 0} onClick={() => move(index, -1)} aria-label={`Move ${format} down`}>↓</Button>
            </li>
          );
        })}
      </ol>
      <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
        <label className="flex items-center gap-2">
          Stop upgrading at
          <select value={draft.cutoff} onChange={(e) => setDraft({ ...draft, cutoff: e.target.value })}>
            {draft.ranking.map((f) => <option key={f} value={f}>{FORMAT_LABEL[f]}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={draft.upgrade} onChange={(e) => setDraft({ ...draft, upgrade: e.target.checked })} />
          Replace files on disk with better formats
        </label>
        <Button tone="primary" disabled={save.isPending} onClick={() => save.mutate()}>Save profile</Button>
        {save.isSuccess && <span className="text-success">Saved.</span>}
      </div>
      <ErrorNote error={save.error} />
    </div>
  );
}

function Profiles() {
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: () => api<Profile[]>("/profiles") });
  const add = useAction(() => post("/profiles", {
    name: `Profile ${(profiles.data?.length ?? 0) + 1}`, ranking: ["issue", "tpb", "volume", "hardcover", "omnibus"], cutoff: "omnibus", upgrade: true,
  }), [["profiles"]]);
  return (
    <>
      
      <ErrorNote error={profiles.error ?? add.error} />
      <div className="grid gap-3 lg:grid-cols-2">{profiles.data?.map((p) => <ProfileEditor key={p.id} profile={p} />)}</div>
      <Button className="mt-3" onClick={() => add.mutate()}>Add profile</Button>
    </>
  );
}

type IndexerRow = { id: number; name: string; kind: "torznab" | "nyaa"; url: string; api_key: string; categories: string; enabled: boolean };

function Indexers() {
  const blank = { name: "", kind: "torznab", url: "", api_key: "", categories: "7030", enabled: true };
  const [form, setForm] = useState(blank);
  const [tested, setTested] = useState<Record<number, string>>({});
  const list = useQuery({ queryKey: ["indexers"], queryFn: () => api<IndexerRow[]>("/indexers") });
  const add = useAction(() => post("/indexers", form).then(() => setForm(blank)), [["indexers"]]);
  const remove = useAction((id: number) => api(`/indexers/${id}`, { method: "DELETE" }), [["indexers"]]);
  const toggle = useAction((i: IndexerRow) => api(`/indexers/${i.id}`, { method: "PUT", body: { ...i, enabled: !i.enabled } }), [["indexers"]]);
  const test = useAction((id: number) => post(`/indexers/${id}/test`)
    .then((r) => setTested((t) => ({ ...t, [id]: (r as { result: string }).result })))
    .catch((e: Error) => setTested((t) => ({ ...t, [id]: `Failed: ${e.message}` }))));
  const nyaa = form.kind === "nyaa";
  const addNyaa = useAction(
    () => (post("/indexers", { ...blank, kind: "nyaa", name: "Nyaa", url: "https://nyaa.si", categories: "3_1" }) as Promise<IndexerRow>)
      .then((i) => { test.mutate(i.id); }),
    [["indexers"]],
  );
  return (
    <>
      
      <p className="mb-2 text-sm text-muted">
        Jackett and Prowlarr indexers are added by their Torznab address and API key. A torrent found by an indexer is
        loaded into qBittorrent as a pack with nothing downloading; CorgArr then turns on only the files it needs.
      </p>
      <ErrorNote error={list.error ?? add.error ?? addNyaa.error ?? remove.error ?? toggle.error} />
      {list.data && !list.data.some((i) => i.kind === "nyaa") && (
        <p className="mb-3"><Button tone="primary" disabled={addNyaa.isPending} onClick={() => addNyaa.mutate()}>Add nyaa.si</Button></p>
      )}
      {list.data?.length === 0 && <Empty>No indexers yet.</Empty>}
      <ul className="text-sm">
        {list.data?.map((i) => (
          <li key={i.id} className="flex flex-wrap items-center gap-2 border-t border-line py-1.5">
            <span className="font-medium">{i.name}</span>
            <Badge tone="muted">{i.kind === "nyaa" ? "nyaa RSS" : "Torznab"}</Badge>
            <span className="min-w-0 flex-1 truncate text-muted">{i.url}</span>
            {tested[i.id] && <span className={tested[i.id].startsWith("OK") ? "text-success" : "text-error"}>{tested[i.id]}</span>}
            <label className="flex items-center gap-1"><input type="checkbox" checked={i.enabled} onChange={() => toggle.mutate(i)} /> On</label>
            <Button disabled={test.isPending} onClick={() => test.mutate(i.id)}>Test</Button>
            <Button tone="danger" onClick={() => remove.mutate(i.id)}>Remove</Button>
          </li>
        ))}
      </ul>
      <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
        <select value={form.kind} aria-label="Indexer type" onChange={(e) => setForm(e.target.value === "nyaa"
          ? { ...blank, kind: "nyaa", name: "Nyaa", url: "https://nyaa.si", categories: "3_1" } : blank)}>
          <option value="torznab">Torznab (Jackett, Prowlarr)</option>
          <option value="nyaa">nyaa.si RSS</option>
        </select>
        <input className="w-32" placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <input className="min-w-64 flex-1" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })}
          placeholder={nyaa ? "https://nyaa.si" : "Torznab address, e.g. http://192.168.1.71:9696/1"} />
        {!nyaa && <input className="w-48" type="password" placeholder="API key" autoComplete="off" value={form.api_key}
          onChange={(e) => setForm({ ...form, api_key: e.target.value })} />}
        <input className="w-28" placeholder="Categories" value={form.categories} title={nyaa ? "3_1 is Literature, English-translated" : "7030 is Comics"}
          onChange={(e) => setForm({ ...form, categories: e.target.value })} />
        <Button disabled={!form.name || !form.url || add.isPending}>Add indexer</Button>
      </form>
      <p className="mt-1 text-xs text-muted">
        {nyaa ? "Category 3_1 is Literature, English-translated. CorgArr reads the RSS feed itself; qBittorrent fetches the torrent."
          : "Jackett: use “Copy Torznab Feed”. Prowlarr: http://host:9696/<indexer id>. Category 7030 is Comics; leave empty for all."}
      </p>
    </>
  );
}

type Extension = { pkgName: string; name: string; lang: string; versionName: string; isInstalled: boolean; hasUpdate: boolean; isObsolete: boolean };

/** What each installed source is used for, so a comic is never offered a manga site and the reverse. */
function SourceKinds() {
  const sources = useQuery({ queryKey: ["sw-sources", "all"], queryFn: () => api<Source[]>("/suwayomi/sources"), retry: false });
  const set = useAction(
    (v: { id: string; kind: string }) => api(`/suwayomi/sources/${v.id}/kind`, { method: "PUT", body: { kind: v.kind } }),
    [["sw-sources"]],
  );
  return (
    <>
      <h2>Sources: used for</h2>
      <p className="mb-2 text-sm text-muted">
        Each installed extension provides one or more sources. Say whether a source serves comics or manga; a series is
        then only offered the sources of its own kind.
      </p>
      <ErrorNote error={sources.error ?? set.error} />
      {sources.data?.length === 0 && <Empty>No sources yet. Install an extension above.</Empty>}
      <ul className="max-w-2xl text-sm">
        {sources.data?.map((s) => (
          <li key={s.id} className="flex items-center gap-2 border-t border-line py-1.5">
            <span className="min-w-0 flex-1 truncate">{s.displayName}</span>
            <select value={s.kind} disabled={set.isPending} aria-label={`${s.displayName} is used for`}
              onChange={(e) => set.mutate({ id: s.id, kind: e.target.value })}>
              <option value="both">Comics and manga</option>
              <option value="comic">Comics only</option>
              <option value="manga">Manga only</option>
            </select>
          </li>
        ))}
      </ul>
    </>
  );
}

function Extensions() {
  const [url, setUrl] = useState("");
  const [filter, setFilter] = useState("");
  const data = useQuery({
    queryKey: ["sw-extensions"],
    queryFn: () => api<{ stores: { indexUrl: string; name: string }[]; extensions: Extension[] }>("/suwayomi/extensions"),
    retry: false,
  });
  const keys = [["sw-extensions"], ["sw-sources"]];
  const addStore = useAction(() => post("/suwayomi/stores", { index_url: url.trim() }).then(() => setUrl("")), keys);
  const removeStore = useAction((u: string) => api(`/suwayomi/stores?index_url=${encodeURIComponent(u)}`, { method: "DELETE" }), keys);
  const act = useAction((v: { pkg: string; action: string }) => post("/suwayomi/extensions", { pkg_name: v.pkg, action: v.action }), keys);
  const text = filter.toLowerCase();
  const shown = data.data?.extensions
    .filter((e) => e.isInstalled || (text && `${e.name} ${e.lang}`.toLowerCase().includes(text)))
    .sort((a, b) => Number(b.isInstalled) - Number(a.isInstalled) || a.name.localeCompare(b.name))
    .slice(0, 100);
  return (
    <>
      <h2>Suwayomi extensions</h2>
      <p className="mb-2 text-sm text-muted">
        Suwayomi runs inside CorgArr without its own interface. It ships with no sources: add the index URL of an
        extension repository you trust, then install the extensions you want.
      </p>
      <ErrorNote error={data.error ?? addStore.error ?? removeStore.error ?? act.error} />
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); addStore.mutate(); }}>
        <input className="flex-1" placeholder="Extension repository index URL (https://…/index.min.json)" value={url} onChange={(e) => setUrl(e.target.value)} />
        <Button disabled={!url.trim() || addStore.isPending}>Add repository</Button>
      </form>
      <ul className="mt-2 text-sm">
        {data.data?.stores.map((s) => (
          <li key={s.indexUrl} className="flex items-center gap-2 border-t border-line py-1">
            <span className="min-w-0 flex-1 truncate">{s.name || s.indexUrl}</span>
            <Button tone="danger" onClick={() => removeStore.mutate(s.indexUrl)}>Remove</Button>
          </li>
        ))}
      </ul>
      {data.data && data.data.stores.length === 0 && <Empty>No extension repository added yet.</Empty>}
      {!!data.data?.extensions.length && (
        <>
          <input className="mt-3 w-full" placeholder="Find an extension by name or language" value={filter} onChange={(e) => setFilter(e.target.value)} />
          <table className="mt-2 w-full">
            <tbody>
              {shown?.map((e) => (
                <tr key={e.pkgName}>
                  <td>{e.name}</td>
                  <td className="text-muted">{e.lang}</td>
                  <td className="text-muted">{e.versionName}</td>
                  <td>{e.isObsolete ? <Badge tone="bad">Obsolete</Badge> : e.isInstalled ? <Badge tone="good">Installed</Badge> : null}</td>
                  <td className="text-right">
                    {e.hasUpdate && <Button disabled={act.isPending} onClick={() => act.mutate({ pkg: e.pkgName, action: "update" })}>Update</Button>}{" "}
                    {e.isInstalled
                      ? <Button tone="danger" disabled={act.isPending} onClick={() => act.mutate({ pkg: e.pkgName, action: "uninstall" })}>Uninstall</Button>
                      : <Button disabled={act.isPending} onClick={() => act.mutate({ pkg: e.pkgName, action: "install" })}>Install</Button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {shown?.length === 0 && <p className="mt-2 text-sm text-muted">Nothing installed. Type above to find an extension.</p>}
        </>
      )}
    </>
  );
}

function Users() {
  const users = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users") });
  const [form, setForm] = useState({ username: "", password: "", role: "user" });
  const add = useAction(() => post("/users", form).then(() => setForm({ username: "", password: "", role: "user" })), [["users"]]);
  const remove = useAction((id: number) => api(`/users/${id}`, { method: "DELETE" }), [["users"]]);
  return (
    <>
      
      <ErrorNote error={users.error ?? add.error ?? remove.error} />
      <ul className="text-sm">
        {users.data?.map((u) => (
          <li key={u.id} className="flex items-center gap-2 border-t border-line py-1">
            <span className="flex-1">{u.username}</span>
            <Badge tone={u.role === "admin" ? "good" : "muted"}>{u.role}</Badge>
            <Button tone="danger" onClick={() => { if (confirm(`Delete user "${u.username}" and their requests?`)) remove.mutate(u.id); }}>Delete</Button>
          </li>
        ))}
      </ul>
      <form className="mt-3 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
        <input placeholder="Username" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} autoComplete="off" />
        <input placeholder="Password (8+ characters)" type="password" value={form.password} autoComplete="new-password"
          onChange={(e) => setForm({ ...form, password: e.target.value })} />
        <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} aria-label="Role">
          <option value="user">User</option>
          <option value="admin">Admin</option>
        </select>
        <Button disabled={!form.username || form.password.length < 8 || add.isPending}>Add user</Button>
      </form>
    </>
  );
}

const TABS: { id: string; label: string; about: string }[] = [
  { id: "general", label: "General", about: "How requests, searches and files are handled." },
  { id: "client", label: "Download client", about: "The qBittorrent that does all torrent transfers. CorgArr only calls its Web API." },
  { id: "indexers", label: "Indexers", about: "" },
  { id: "metadata", label: "Metadata", about: "Where series, issue and cover data come from. Manga uses AniList and needs no key." },
  { id: "suwayomi", label: "Suwayomi", about: "" },
  { id: "profiles", label: "Format profiles", about: "" },
  { id: "users", label: "Users", about: "" },
];

export default function Settings() {
  const fromHash = () => TABS.find((t) => t.id === window.location.hash.slice(1))?.id ?? "general";
  const [tab, setTab] = useState(fromHash);
  useEffect(() => {
    const onHash = () => setTab(fromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const current = TABS.find((t) => t.id === tab)!;
  return (
    <>
      <h1>Settings</h1>
      <div role="tablist" className="mt-3 flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={t.id === tab} onClick={() => { window.location.hash = t.id; }}
            className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm ${
              t.id === tab ? "border-brand text-brand" : "border-transparent text-muted hover:text-ink"}`}>
            {t.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" className="settings-panel pt-4">
        {current.about && <p className="mb-4 text-sm text-muted">{current.about}</p>}
        {tab === "general" && <SettingsForm groups={["Requests", "Downloads", "Files"]} />}
        {tab === "client" && <SettingsForm groups={["qBittorrent"]} test="qbittorrent" />}
        {tab === "indexers" && <Indexers />}
        {tab === "metadata" && <SettingsForm groups={["Metadata"]} />}
        {tab === "suwayomi" && (<><SettingsForm groups={["Suwayomi", "FlareSolverr"]} test="suwayomi" /><Extensions /><SourceKinds /></>)}
        {tab === "profiles" && <Profiles />}
        {tab === "users" && <Users />}
      </div>
    </>
  );
}
