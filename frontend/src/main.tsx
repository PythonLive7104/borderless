import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";
import { initAnalytics, storedConsent } from "./lib/analytics";
import { initSelfTracker } from "./lib/selfTracker";
import { captureAttribution, captureReferral } from "./lib/attribution";
import { initPWA } from "./lib/pwa";
import { tokens } from "./lib/api";

if (storedConsent() === "granted") initAnalytics();
// Before React renders, because this is the one moment the gclid is still in
// the URL. Here rather than in a layout: ads are often pointed straight at
// /signup, which never mounts the marketing layout.
captureAttribution();
// Last-touch, unlike attribution: a friend's link should earn them credit even
// if the visitor first arrived some other way months ago.
captureReferral();
initSelfTracker(); // we run our own bot protection on trynobot.com
// Installability. Registers the service worker in production only and
// captures the install prompt; does nothing at all where unsupported.
initPWA();
// A signed-in visitor opening the dashboard waits on /me and then the workspace
// list before the router can ask for the dashboard code. Start downloading that
// code now, in parallel; React.lazy reuses the same module, so nothing is fetched
// twice. Only when a session exists, so visitors never pay for it.
if (/^\/dashboard\/?$/.test(window.location.pathname) && tokens.access) {
  import("./components/dashboard/DashboardLayout");
  import("./pages/dashboard/Overview");
}
const root = document.getElementById("root")!;
const app = (
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
// Prerendered (marketing) pages arrive with server HTML -> hydrate.
// App routes (dashboard/admin) arrive empty -> client render.
if (root.hasChildNodes()) ReactDOM.hydrateRoot(root, app);
else ReactDOM.createRoot(root).render(app);
