import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api";
import { Button, Dialog, Empty, ErrorNote, Loading, post, Secret, useAction, useUnsaved } from "../ui";

type Value = boolean | string | string[];
type Setting = {
  key: string | null; label: string; help: string; kind: "toggle" | "text" | "choice" | "choices" | "note";
  value: Value | null; secret: boolean; lines: boolean; options: { value: string; label: string }[]; enabled: boolean;
};
type Answer = { settings: Setting[]; refused?: string[] };

const same = (a: Value | null, b: Value | null) =>
  Array.isArray(a) || Array.isArray(b) ? JSON.stringify([...((a as string[]) ?? [])].sort()) === JSON.stringify([...((b as string[]) ?? [])].sort()) : (a ?? "") === (b ?? "");

/** Mounted only while there are edits: a page can ask about one form at a time, and the page below has one too. */
function Unsaved() { useUnsaved(true); return null; }

function Field({ setting: s, value, onChange }: { setting: Setting; value: Value | null; onChange: (v: Value) => void }) {
  const help = s.help && <span className="whitespace-pre-line break-words text-xs text-muted">{s.help}</span>;
  if (s.kind === "note") return <p className="flex flex-col gap-1 text-sm">{s.label}{help}</p>;
  if (s.kind === "toggle") return (
    <label className="flex items-start gap-2 text-sm">
      <input type="checkbox" className="mt-0.5" checked={value === true} disabled={!s.enabled} onChange={(e) => onChange(e.target.checked)} />
      <span className="flex min-w-0 flex-col gap-1">{s.label}{help}</span>
    </label>
  );
  if (s.kind === "choices") {
    const chosen = s.options.map((o) => o.value).filter((v) => (value as string[] | null)?.includes(v));
    return (
      <fieldset className="flex flex-col gap-1 text-sm" disabled={!s.enabled}>
        <legend className="mb-1">{s.label}</legend>
        {help}
        <div className="grid max-h-56 gap-1 overflow-y-auto rounded border border-line p-2 sm:grid-cols-2">
          {s.options.map((o) => (
            <label key={o.value} className="flex items-start gap-2">
              <input type="checkbox" className="mt-0.5" checked={chosen.includes(o.value)}
                onChange={(e) => onChange(e.target.checked ? [...chosen, o.value] : chosen.filter((v) => v !== o.value))} />
              <span className="min-w-0 break-words">{o.label}</span>
            </label>
          ))}
        </div>
      </fieldset>
    );
  }
  const text = (value as string | null) ?? "";
  if (s.secret) return <Secret label={s.label} saved={(s.value as string | null) ?? ""} value={text} disabled={!s.enabled} onChange={onChange}>{help}</Secret>;
  return (
    <label className="flex flex-col gap-1 text-sm">
      <span className="break-words">{s.label}</span>
      {s.kind === "choice" ? (
        <select value={text} disabled={!s.enabled} onChange={(e) => onChange(e.target.value)}>
          {!s.options.some((o) => o.value === text) && <option value={text} disabled>Not set</option>}
          {s.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
      ) : s.lines ? (
        <textarea rows={3} value={text} disabled={!s.enabled} spellCheck={false} onChange={(e) => onChange(e.target.value)} />
      ) : (
        <input type="text" value={text} disabled={!s.enabled} spellCheck={false} autoComplete="off" onChange={(e) => onChange(e.target.value)} />
      )}
      {help}
    </label>
  );
}

/** The window with the settings an installed Suwayomi source has of its own. */
export default function SourceSettings({ source, onClose }: { source: { id: string; displayName: string }; onClose: () => void }) {
  const client = useQueryClient();
  const path = `/suwayomi/sources/${source.id}`, key = ["sw-source-settings", source.id];
  const saved = useQuery({ queryKey: key, queryFn: () => api<Answer>(`${path}/settings`), retry: false, gcTime: 0, refetchOnWindowFocus: false });
  const settings = saved.data?.settings ?? [];
  const [edits, setEdits] = useState<Record<string, Value>>({});
  const changed = settings.filter((s) => s.key !== null && s.key in edits && !same(edits[s.key], s.value));
  const dirty = changed.length > 0;
  const test = useAction(() => post(`${path}/test`), [key]);  // some sources fill in their lists once they are logged in
  const save = useAction(async () => {
    test.reset();
    const sent = Object.fromEntries(changed.map((s) => [s.key!, edits[s.key!]]));
    const now = await api<Answer>(`${path}/settings`, { method: "PUT", body: { values: sent } });
    client.setQueryData(key, now);
    setEdits((was) => Object.fromEntries(Object.entries(was).filter(([k, v]) => v !== sent[k])));  // keep what was typed meanwhile
    return now;
  }, [key, ["sw-sources"], ["sw-search"], ["sw-chapters"]]);
  const refused = (save.data as Answer | undefined)?.refused ?? [];
  const titles = (test.data as { titles: number } | undefined)?.titles;
  const close = () => { if (!save.isPending && (!dirty || confirm("Close without saving? Your changes are lost."))) onClose(); };
  return (
    <Dialog title={`Source settings: ${source.displayName}`} onClose={close}>
      {dirty && <Unsaved />}
      {saved.isLoading && <Loading />}
      <ErrorNote error={saved.error} />
      {saved.data && settings.length === 0 && <Empty>This source has no settings.</Empty>}
      {settings.length > 0 && (
        <form className="flex flex-col gap-4" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          {settings.map((s, i) => (
            <Field key={s.key ?? i} setting={s} value={s.key !== null && s.key in edits ? edits[s.key] : s.value}
              onChange={(v) => { save.reset(); test.reset(); setEdits((was) => ({ ...was, [s.key!]: v })); }} />
          ))}
          {settings.some((s) => /restart/i.test(`${s.label} ${s.help}`)) && (
            <p className="text-sm text-muted">Where a setting asks for a restart, none is normally needed: Suwayomi loads the source again after each change.</p>
          )}
          {/* stays in view in a long window, so the answer to a button is seen */}
          <div className="sticky -bottom-5 -mx-5 -mb-5 border-t border-line bg-main px-5 py-3">
            <ErrorNote error={save.error ?? test.error} />
            <div className="flex flex-wrap items-center gap-2">
              <Button tone="primary" disabled={!dirty || save.isPending}>{save.isPending ? "Saving…" : "Save"}</Button>
              <Button type="button" disabled={dirty || save.isPending || test.isPending} title={dirty ? "Save first: the test uses the saved settings" : undefined}
                onClick={() => { save.reset(); test.mutate(); }}>{test.isPending ? "Testing…" : "Test source"}</Button>
              <span role="status" className="text-sm">
                {dirty ? <span className="text-warning">Not saved yet</span>
                  : titles !== undefined ? <span className={titles ? "text-success" : "text-warning"}>{titles
                      ? `The source answers: its first page has ${titles} titles.${settings.some((s) => s.secret && s.value) ? " Some sources use the login only for chapters, so this does not prove the login." : ""}`
                      : "The source answers, but lists no titles."}</span>
                  : refused.length ? <span className="text-warning">The source did not take: {refused.join(", ")}.</span>
                  : save.isSuccess && <span className="text-success">Saved.</span>}
              </span>
            </div>
          </div>
        </form>
      )}
    </Dialog>
  );
}
