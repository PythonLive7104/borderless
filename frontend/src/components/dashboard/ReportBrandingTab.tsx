import { useState } from "react";
import { orgApi, type Organization } from "../../lib/api";
import { useWorkspace } from "../../context/WorkspaceContext";
import Button from "../ui/Button";

const inputCls = "w-full rounded-xl border border-line bg-white px-4 py-2.5 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20";

/** How this workspace's client reports are branded. Text and one colour only. */
export default function ReportBrandingTab({ org }: { org: Organization }) {
  const { reload } = useWorkspace();
  const canEdit = org.role === "owner" || org.role === "admin";
  const [name, setName] = useState(org.report_brand_name || "");
  const [accent, setAccent] = useState(org.report_accent || "");
  const [note, setNote] = useState(org.report_note || "");
  const [hide, setHide] = useState(!!org.report_hide_attribution);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function save() {
    setBusy(true); setMsg(null);
    try {
      await orgApi.update(org.id, { report_brand_name: name.trim(), report_accent: accent.trim(),
        report_note: note.trim(), report_hide_attribution: hide });
      await reload();
      setMsg({ ok: true, text: "Saved. New reports use this branding." });
    } catch (e: any) {
      setMsg({ ok: false, text: e?.data?.report_accent?.[0] || e?.data?.detail || "Could not save." });
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-5">
      <p className="text-sm text-fg-muted">
        Branding for the PDF client reports from <b>{org.name}</b>. It applies to this workspace only, so each client can carry its own.
      </p>
      {!canEdit && <div className="rounded-lg bg-warning/10 px-3 py-2 text-sm text-amber-700">Only Owners and Admins can change this.</div>}
      <label className="block"><span className="text-sm font-semibold">Name shown at the top</span>
        <input className={`${inputCls} mt-1`} value={name} maxLength={80} disabled={!canEdit}
          onChange={(e) => setName(e.target.value)} placeholder={`${org.name} (default)`} />
        <span className="mt-1 block text-xs text-fg-dim">Usually your agency's name.</span></label>
      <label className="block"><span className="text-sm font-semibold">Accent colour</span>
        <div className="mt-1 flex items-center gap-2">
          <input type="color" disabled={!canEdit} value={/^#[0-9a-f]{6}$/i.test(accent) ? accent : "#2563eb"}
            onChange={(e) => setAccent(e.target.value)} className="h-10 w-12 cursor-pointer rounded border border-line bg-white" />
          <input className={inputCls} value={accent} maxLength={7} disabled={!canEdit}
            onChange={(e) => setAccent(e.target.value)} placeholder="#2563eb (default)" />
        </div></label>
      <label className="block"><span className="text-sm font-semibold">Note at the bottom (optional)</span>
        <textarea className={`${inputCls} mt-1`} rows={3} maxLength={300} disabled={!canEdit}
          value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Questions? Contact your account manager at…" /></label>
      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1" checked={hide} disabled={!canEdit} onChange={(e) => setHide(e.target.checked)} />
        <span>Leave out the "Traffic scoring by TryNoBot" line.</span>
      </label>
      {msg && <div className={`text-sm ${msg.ok ? "text-emerald-700" : "text-red-600"}`}>{msg.text}</div>}
      {canEdit && <Button onClick={save} disabled={busy}>{busy ? "Saving…" : "Save branding"}</Button>}
    </div>
  );
}
