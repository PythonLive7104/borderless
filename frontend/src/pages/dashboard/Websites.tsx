import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import PageNote from "../../components/dashboard/PageNote";
import HelpVideo from "../../components/dashboard/HelpVideo";
import { useWorkspace } from "../../context/WorkspaceContext";
import { websiteApi, billingApi, type Website, type Usage } from "../../lib/api";
import Button from "../../components/ui/Button";
import Modal from "../../components/ui/Modal";
import Field from "../../components/auth/Field";
import StatusBadge from "../../components/ui/StatusBadge";
import { useDialog } from "../../context/DialogContext";

// One plain sentence under the badge. A badge alone tells someone their site is
// quiet; this tells them what to do about it.
function stateHint(s: Website): string {
  const seen = s.last_event_at ? new Date(s.last_event_at) : null;
  const days = seen ? Math.floor((Date.now() - seen.getTime()) / 86_400_000) : 0;
  switch (s.live_state) {
    case "waiting":
      return "Nothing has reached us yet. Paste the snippet into your site — the badge turns green on the first visitor.";
    case "idle":
      return days > 0
        ? `Last visitor ${days} day${days === 1 ? "" : "s"} ago. If the site is still live, check the snippet is still on the page.`
        : "No visitors recently. If the site is still live, check the snippet is still on the page.";
    case "error":
      return "We hit a problem checking this site. Open it for details.";
    default:
      return seen ? `Last visitor ${timeAgo(seen)}.` : "Protecting visitors.";
  }
}

function timeAgo(d: Date): string {
  const mins = Math.floor((Date.now() - d.getTime()) / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs} hour${hrs === 1 ? "" : "s"} ago`;
  const days = Math.floor(hrs / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

export default function Websites() {
  const { confirm } = useDialog();
  const { current } = useWorkspace();
  const navigate = useNavigate();
  const [sites, setSites] = useState<Website[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ name: "", domain: "", url: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const canManage = current?.role === "owner" || current?.role === "admin";

  const [usage, setUsage] = useState<Usage | null>(null);
  async function load() {
    if (!current) return;
    setLoading(true);
    try { setSites((await websiteApi.list(current.id)).results); } finally { setLoading(false); }
    billingApi.usage(current.id).then(setUsage).catch(() => {});
  }
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [current?.id]);

  async function create(e: React.FormEvent) {
    e.preventDefault(); setErr(""); setBusy(true);
    try {
      const site = await websiteApi.create({ organization: current!.id, ...form });
      setOpen(false); setForm({ name: "", domain: "", url: "" });
      // Take them straight to the new site's install page (snippet + verify),
      // which now also nudges them to set up Traffic Rules protection.
      navigate(`/dashboard/websites/${site.id}`);
    } catch (e: any) { setErr(e.data?.detail || e.message); } finally { setBusy(false); }
  }

  async function remove(id: number) {
    if (!(await confirm({
      title: "Delete this website?",
      message: "Tracking stops immediately and its traffic rules stop being applied.",
      confirmLabel: "Delete website",
    }))) return;
    await websiteApi.remove(id); load();
  }

  return (
    <div>
      <PageNote id="websites">Add every website you want to protect here. Each one gives you a small code snippet to paste into your site — once it's in, we start checking your visitors. <b>Add a website, then open it to get the snippet.</b></PageNote>
      <HelpVideo name="website" minutes="3 min"
        title="How to add your website" />
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-extrabold tracking-tight">Websites</h1>
          <p className="mt-1 text-sm text-fg-muted">
            Sites you're tracking in {current?.name}.
            {usage && (
              <span className="ml-1 font-semibold text-fg">
                {usage.websites.used}{usage.websites.limit ? ` of ${usage.websites.limit}` : ""} used
                {usage.websites.limit ? (usage.on_trial ? " on your trial" : " on your plan") : ""}.
              </span>
            )}
          </p>
        </div>
        {canManage && <Button onClick={() => setOpen(true)}>+ Add website</Button>}
      </div>

      {loading ? (
        <div className="mt-8 grid place-items-center py-16"><div className="h-8 w-8 animate-spin rounded-full border-2 border-line border-t-brand" /></div>
      ) : sites.length === 0 ? (
        <div className="card shadow-soft mt-6 p-10 text-center">
          <h2 className="text-lg font-bold">No websites yet</h2>
          <p className="mx-auto mt-2 max-w-sm text-sm text-fg-muted">Add your first website to get a tracking ID and installation snippet.</p>
          {canManage && <Button className="mt-4" onClick={() => setOpen(true)}>+ Add website</Button>}
        </div>
      ) : (
        <div className="mt-6 grid gap-4 sm:grid-cols-2">
          {sites.map((s) => (
            <div key={s.id} className="card card-hover shadow-soft p-5">
              <div className="flex items-start justify-between">
                <div>
                  <Link to={`/dashboard/websites/${s.id}`} className="text-base font-bold hover:text-brand">{s.name}</Link>
                  <div className="text-sm text-fg-muted">{s.domain}</div>
                </div>
                <StatusBadge status={s.live_state} />
              </div>
              {s.safe_browsing_flagged && (
                <div className="mt-2 rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-xs text-red-600">
                  <b>Flagged by Google Safe Browsing.</b> Browsers show a red warning before your
                  page loads. Open{" "}
                  <a href="https://search.google.com/search-console" target="_blank" rel="noopener noreferrer"
                    className="underline">Search Console</a>{" "}
                  → Security Issues, fix the cause, then Request Review.
                </div>
              )}
              <p className="mt-2 text-xs text-fg-muted">{stateHint(s)}</p>
              <div className="mt-4 flex items-center justify-between">
                <code className="rounded bg-bg-mute px-2 py-1 text-xs text-fg-muted">{s.tracking_id}</code>
                <div className="flex gap-2">
                  <Link to={`/dashboard/websites/${s.id}`} className="text-sm font-semibold text-brand hover:underline">Install</Link>
                  {canManage && <button onClick={() => remove(s.id)} className="text-sm text-red-500 hover:underline">Delete</button>}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      <Modal open={open} onClose={() => setOpen(false)} title="Add website">
        <form onSubmit={create} className="space-y-4">
          <Field label="Website name" value={form.name} onChange={(v) => setForm({ ...form, name: v })} placeholder="Acme Store" />
          <Field label="Domain" value={form.domain} onChange={(v) => setForm({ ...form, domain: v })} placeholder="acme.com" />
          <Field label="Full URL (optional)" value={form.url} onChange={(v) => setForm({ ...form, url: v })} placeholder="https://acme.com" required={false} />
          {err && <div className="rounded-lg bg-danger/5 px-3 py-2 text-sm text-red-600">{err}</div>}
          <Button type="submit" className="w-full">{busy ? "Adding…" : "Add website"}</Button>
        </form>
      </Modal>
    </div>
  );
}
