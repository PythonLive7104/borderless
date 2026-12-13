import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import Modal from "../ui/Modal";
import Button from "../ui/Button";
import { feedbackApi, type FeedbackCategory } from "../../lib/api";
import { useWorkspace } from "../../context/WorkspaceContext";

const CATEGORIES: { value: FeedbackCategory; label: string }[] = [
  { value: "usefulness", label: "How useful it is" },
  { value: "accuracy", label: "Detection accuracy" },
  { value: "false_positive", label: "Real visitors flagged" },
  { value: "missing_feature", label: "Something is missing" },
  { value: "integration", label: "Trouble connecting or installing" },
  { value: "other", label: "Something else" },
];
const RATINGS = ["Poor", "Fair", "Okay", "Good", "Great"];
const field = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-brand";

/** Header button that opens a short product-feedback form. Feedback is read by
 *  the team but not answered from here, and the form says so; anything that
 *  needs help goes to the contact page. */
export default function FeedbackButton() {
  const { current } = useWorkspace();
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const [category, setCategory] = useState<FeedbackCategory>("usefulness");
  const [rating, setRating] = useState<number | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [err, setErr] = useState("");

  function close() {
    if (busy) return;
    setOpen(false);
    // Reset after the thank-you so the next opening starts clean.
    if (done) { setDone(false); setRating(null); setMessage(""); setCategory("usefulness"); }
    setErr("");
  }

  async function send(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    if (!message.trim() && rating === null) { setErr("Add a rating or a few words."); return; }
    setBusy(true);
    try {
      await feedbackApi.send({ category, rating, message: message.trim(), page: pathname, organization: current?.id ?? null });
      setDone(true);
    } catch (e: any) {
      setErr(e?.data?.error || "Couldn't send that. Please try again.");
    } finally { setBusy(false); }
  }

  return (
    <>
      <button type="button" onClick={() => setOpen(true)}
        className="hidden items-center gap-1.5 rounded-lg border border-line px-2.5 py-1.5 text-xs font-semibold text-fg-muted hover:border-brand/40 hover:text-fg sm:flex"
        title="Tell us what's working and what isn't">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
        Feedback
      </button>

      <Modal open={open} onClose={close} title={done ? "Thank you" : "Send feedback"}>
        {done ? (
          <div>
            <p className="text-sm text-fg-muted">Thanks, we read all of it and use it to decide what to fix and build next.</p>
            <Button className="mt-4" onClick={close}>Close</Button>
          </div>
        ) : (
          <form onSubmit={send}>
            <p className="text-sm text-fg-muted">
              Tell us what's working and what isn't. We read every note but can't reply from here. If you need help with something,
              use the <Link to="/contact" onClick={close} className="underline">contact page</Link>.
            </p>
            <label className="mt-4 block text-sm font-semibold">What is it about?
              <select className={field} value={category} onChange={(e) => setCategory(e.target.value as FeedbackCategory)}>
                {CATEGORIES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
              </select>
            </label>
            <div className="mt-4">
              <div className="text-sm font-semibold">Overall, how are you finding TryNoBot? <span className="font-normal text-fg-dim">(optional)</span></div>
              <div className="mt-2 flex gap-1.5" role="radiogroup" aria-label="Overall rating">
                {RATINGS.map((label, i) => (
                  <button key={label} type="button" role="radio" aria-checked={rating === i + 1}
                    onClick={() => setRating(rating === i + 1 ? null : i + 1)}
                    className={`flex-1 rounded-lg border px-2 py-1.5 text-xs font-semibold transition ${rating === i + 1 ? "border-brand bg-brand text-white" : "border-line text-fg-muted hover:border-brand/50"}`}>
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <label className="mt-4 block text-sm font-semibold">Your feedback
              <textarea className={field} rows={4} maxLength={2000} value={message} onChange={(e) => setMessage(e.target.value)}
                placeholder={category === "false_positive" ? "Which visits looked wrong? You can also use \"This was a real person\" in the Click Log." : "What's working, what isn't, what's missing?"} />
            </label>
            {err && <p className="mt-3 text-sm text-red-600">{err}</p>}
            <div className="mt-4 flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={close}>Cancel</Button>
              <Button type="submit" disabled={busy}>{busy ? "Sending…" : "Send feedback"}</Button>
            </div>
          </form>
        )}
      </Modal>
    </>
  );
}
