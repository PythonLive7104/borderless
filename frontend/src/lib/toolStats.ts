import { http } from "./api";

/** First-party, cookie-less counters for the free tools: a page load ("view")
 *  and a finished use ("complete"). Sends the tool slug and the event name and
 *  nothing else: no inputs, no ids, no cookies. Independent of the Google tag
 *  and of cookie consent, because nothing here identifies anyone. Fire and
 *  forget: it can never break a tool. */
export function countTool(tool: string, event: "view" | "complete") {
  if (typeof window === "undefined") return;
  try {
    http.post("/v1/tool-events/", { tool, event }, false).catch(() => { /* ignore */ });
  } catch { /* ignore */ }
}
