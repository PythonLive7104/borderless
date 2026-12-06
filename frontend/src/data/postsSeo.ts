import type { Post } from "./posts";

/** Search-intent articles added for the SEO programme.
 *
 *  Same house rules as posts.ts: no invented statistics, no performance or
 *  savings claim we cannot substantiate, and anything about how an ad platform
 *  behaves is stated cautiously with a pointer to check the platform's current
 *  documentation, because those rules change. Every article says what the
 *  method cannot prove, and none of them treats "suspicious" as "confirmed
 *  fraud". Each is written to be useful without buying anything.
 */
export const SEO_POSTS: Post[] = [
  {
    slug: "how-to-detect-click-fraud",
    title: "How to detect click fraud: a practical guide for advertisers",
    description:
      "What click fraud looks like in your data, the checks that separate it from ordinary bad traffic, and what you can and cannot prove before you ask an ad platform for help.",
    date: "2026-12-06",
    readMinutes: 8,
    tag: "Diagnostics",
    blocks: [
      { kind: "p", text: "Click fraud is hard to prove and easy to suspect. Almost every account has some low-quality traffic, and most of it is not malicious: accidental taps, slow pages, in-app browsers that close early. The useful question is not \"is there fraud?\" but \"is there a pattern that cannot be explained by ordinary bad traffic?\" This guide is about finding that pattern." },
      { kind: "h2", text: "What click fraud usually looks like" },
      { kind: "p", text: "Fraudulent or automated clicks rarely announce themselves. They show up as patterns across many visits rather than as one obviously fake click." },
      { kind: "table", head: ["Pattern", "Why it is worth a look"], rows: [
        ["The same IP or small range clicking repeatedly", "One household or office can click twice. Dozens of paid clicks from one address in a day is not browsing."],
        ["Visits of one second or less, in bulk", "A real person who lands on your page almost always spends more than a blink. Bulk instant exits from one source suggest nothing loaded or nobody was there."],
        ["Traffic from places you do not advertise in", "If you target one country and a large share of paid visits arrive from another, either targeting is off or something else is clicking."],
        ["Clicks bunched into odd hours or exact intervals", "People are irregular. Machines are often not."],
        ["A big gap between ad-platform clicks and sessions you can measure", "Some gap is normal. A gap that grows on one campaign or placement is a lead."],
        ["Plenty of clicks, no conversions, one source", "Weak on its own, but strong when combined with any of the above."],
      ] },
      { kind: "h2", text: "A seven-step check you can run this week" },
      { kind: "ol", items: [
        "Pick one campaign and one date range with enough clicks to mean something. A few dozen clicks tells you nothing; a few thousand might.",
        "Compare clicks reported by the ad platform with sessions in your own analytics. Note the ratio, and write it down so you can compare later.",
        "Break the campaign down by placement, network, device and country. Look for one slice that behaves very differently from the rest.",
        "Export visits with IP address, user agent and timestamp if you can, and count repeats. Our free traffic quality checker does this in your browser without uploading the file.",
        "Look at engagement by slice: time on page, scroll, second pageview. A slice with near-zero engagement and normal cost is where money is going.",
        "Compare conversion rate by slice, with enough volume to trust it. Cheap clicks that never convert are not automatically fraud, but they are not working either.",
        "Check the ad platform's own invalid-activity reporting and billing adjustments, so you know what it has already filtered or credited before you ask for more.",
      ] },
      { kind: "h2", text: "Suspicious is not the same as confirmed" },
      { kind: "p", text: "Be careful with language, internally and with the platform. \"These 340 clicks came from 6 IP addresses, were under one second, and produced no events\" is a finding. \"We were attacked by a competitor\" is a conclusion you usually cannot support from your side of the data. Platforms respond to documented patterns; they do not respond to accusations." },
      { kind: "note", text: "A VPN, a datacenter IP or an unfamiliar browser is not proof of anything on its own. Real people use VPNs. Treat each signal as one piece of evidence and look for several that agree." },
      { kind: "h2", text: "What to do once you have a pattern" },
      { kind: "ul", items: [
        "Document it: dates, campaign, the slice affected, counts and the evidence. A short spreadsheet is enough.",
        "Report it to the ad platform through its invalid-activity channel, with the document attached. Whether anything is credited is the platform's decision, so do not budget on it.",
        "Exclude what you can: bad placements, unwanted networks and, where the platform allows it, specific IP addresses. Exclusion lists have size limits, so keep them for addresses that clearly repeat.",
        "Watch before you block on your own site. A monitor-only period shows what a rule would have caught without turning any real visitor away.",
        "Re-check in two weeks against the baseline you wrote down in step two.",
      ] },
      { kind: "h2", text: "What a file of clicks cannot tell you" },
      { kind: "p", text: "A spreadsheet export cannot see how a visitor behaved on the page, cannot see the network fingerprint of the connection, and cannot see bots that report a perfectly ordinary browser. That is the honest limit of any after-the-fact check, and it is the reason continuous scoring of each visit exists. If your file check finds a pattern, scoring live traffic tells you whether it is still happening and where." },
    ],
    related: [
      { label: "Check a CSV of your visits (free)", to: "/tools/traffic-quality-checker" },
      { label: "How to tell if your Google Ads traffic is real", to: "/blog/how-to-tell-if-your-google-ads-traffic-is-real" },
      { label: "What are invalid ad clicks?", to: "/blog/what-are-invalid-ad-clicks" },
    ],
  },

  {
    slug: "investigate-suspicious-facebook-ads-traffic",
    title: "How to investigate suspicious Facebook and Instagram ads traffic",
    description:
      "A step-by-step way to check whether Meta ads traffic is real: link clicks versus landing page views, UTM tagging, placement breakdowns and what you can actually act on.",
    date: "2026-12-06",
    readMinutes: 8,
    tag: "Meta Ads",
    blocks: [
      { kind: "p", text: "Meta ads are cheap to click and easy to misread. Reports look healthy while your site shows a lot of visits that vanish at once. Before assuming fraud, it helps to know what Meta's numbers measure, where the ordinary gaps come from, and which levers you really have. This article covers the investigation and is honest about the controls Meta does and does not give you." },
      { kind: "h2", text: "Step 1: Compare link clicks with landing page views" },
      { kind: "p", text: "Meta reports \"link clicks\" when someone taps your ad's link and \"landing page views\" when the page actually loads for them. The two are never equal. Slow pages, in-app browsers that close early and accidental taps all widen the gap. What matters is where the gap is wide: the same campaign, placement or audience repeatedly showing a far bigger gap than the others." },
      { kind: "ul", items: [
        "A wide gap on every campaign usually means a slow or heavy landing page.",
        "A wide gap on one placement or audience points at accidental clicks or low-quality inventory.",
        "A wide gap that appears suddenly, with no change on your side, is worth documenting.",
      ] },
      { kind: "h2", text: "Step 2: Tag every ad so your own analytics can tell them apart" },
      { kind: "p", text: "Meta traffic is only as analysable as its URLs. Add UTM parameters to each ad so your analytics and any traffic-quality tool can group visits by campaign, ad set and placement. For example: utm_source=facebook, utm_medium=paid_social, utm_campaign set to your campaign name." },
      { kind: "note", text: "The fbclid parameter Meta adds is not a reliable sign that a visit was paid: it is also attached to organic shares. A paid-looking utm_medium on your own tags is a more dependable way to tell paid from organic, which is how TryNoBot classifies Meta visits too." },
      { kind: "h2", text: "Step 3: Break results down by placement" },
      { kind: "p", text: "In Ads Manager, break results down by placement and device. Feed, Stories, Reels and Audience Network behave very differently, and a placement that produces many clicks but almost no engagement on your site is where to look first. You can switch off individual placements, which is often the most direct control you have." },
      { kind: "h2", text: "Step 4: Look at engagement on your own site" },
      { kind: "p", text: "Your site sees what Meta cannot: how long visitors stayed, whether they scrolled, whether they went on to a second page, whether they converted. Compare these across placements and campaigns. A slice with near-zero engagement and normal cost is a candidate for waste. The traffic quality checker lets you do this on an export in your browser, with nothing uploaded." },
      { kind: "h2", text: "What you can and cannot act on" },
      { kind: "table", head: ["You can", "You cannot"], rows: [
        ["Turn off placements and networks that perform badly", "Block individual IP addresses inside Ads Manager"],
        ["Tighten audiences, exclusions and bids", "See the address of whoever clicked"],
        ["Report suspicious activity to Meta with your evidence", "Be sure of a credit, which is Meta's decision"],
        ["Handle visitors on your own site: block, redirect or tag by score", "Stop the click from being billed once it has happened"],
      ] },
      { kind: "p", text: "That last row is the honest limit of any third-party tool, including ours. A tool on your site can score each visit and decide what to do with it on your pages. It cannot reach into Meta and stop a click from being counted. Be wary of anyone who says otherwise." },
      { kind: "h2", text: "A workable routine" },
      { kind: "ol", items: [
        "Tag every ad with UTM parameters.",
        "Weekly: compare link clicks to landing page views by placement and note any slice that drifts.",
        "Weekly: compare engagement and conversion rate by the same slices on your own site.",
        "Pause or exclude placements that stay poor across a meaningful number of clicks.",
        "Keep a log of what you saw and what you changed, so any report to Meta has evidence behind it.",
      ] },
    ],
    related: [
      { label: "TryNoBot for Meta Ads advertisers", to: "/for-meta-ads" },
      { label: "Measure your website traffic quality", to: "/blog/measure-website-traffic-quality" },
      { label: "Check a CSV of your visits (free)", to: "/tools/traffic-quality-checker" },
    ],
  },

  {
    slug: "what-are-invalid-ad-clicks",
    title: "What are invalid ad clicks? Types, causes and what platforms filter",
    description:
      "Invalid clicks explained plainly: accidental, automated and deliberate, who is responsible for filtering them, what slips through and how to see them in your own reporting.",
    date: "2026-12-06",
    readMinutes: 7,
    tag: "Basics",
    blocks: [
      { kind: "p", text: "An invalid click is a click on an ad that was never going to lead to genuine interest: it was accidental, automated or deliberate. Advertising platforms have their own definitions and their own filters, and the vocabulary is worth learning because it changes how you read your reports." },
      { kind: "h2", text: "The main kinds" },
      { kind: "table", head: ["Kind", "What it is"], rows: [
        ["Accidental clicks", "A tap that was not meant to be one: a fat-finger on mobile, a button next to the ad, a game screen that shifted. No bad intent, still not a customer."],
        ["Your own and your team's clicks", "Testing your own ads is a common source, and platforms generally ask you not to."],
        ["Automated traffic", "Scripts, headless browsers and crawlers that load pages and sometimes click. Some are harmless and declare themselves; some pretend to be people."],
        ["Deliberate manipulation", "Someone clicking to drain a competitor's budget, or a publisher inflating its own earnings on a network where it hosts ads."],
        ["Click farms and incentivised clicks", "People or software paid to click, with no interest in what is advertised."],
      ] },
      { kind: "h2", text: "General versus sophisticated invalid traffic" },
      { kind: "p", text: "Industry bodies such as the IAB and the Media Rating Council distinguish \"general\" invalid traffic from \"sophisticated\" invalid traffic. In rough terms, the general kind is the easier-to-catch material: declared crawlers, known data-center traffic, obvious non-human patterns. The sophisticated kind is built to look human, and takes behavioural analysis, device and network analysis or manual review to find. The practical meaning for an advertiser: a lot of invalid traffic is caught before you see it, and what is left is the harder part." },
      { kind: "h2", text: "Who is responsible for filtering it" },
      { kind: "p", text: "The platforms say they filter invalid clicks themselves and, for some, credit you for invalid activity they detect later. The details differ by platform and change over time, so check the current help documentation for the platform you use. Two things are worth knowing: first, filtering is automated and never perfect, and second, a platform's decision about what counts as invalid, and whether to credit it, is its own." },
      { kind: "h2", text: "How to see invalid clicks in your own reporting" },
      { kind: "ul", items: [
        "In Google Ads, you can add invalid-click columns to a campaign report to see what has been filtered, and check your billing for adjustments. The exact columns and names change, so look for the current ones.",
        "Compare the clicks your ad platform reports against sessions measured on your own site. The difference is not all invalid, but it is where to start.",
        "Segment by placement, network, country and device. Invalid traffic tends to concentrate rather than spread evenly.",
        "Look at engagement on your own pages. Clicks that never engage and never convert are worth investigating whatever the cause.",
      ] },
      { kind: "h2", text: "What invalid does not mean" },
      { kind: "note", text: "An invalid click is not necessarily fraud, and a low-quality click is not necessarily invalid. A real person who clicked by mistake and left is a wasted click, but not a fraudulent one. Keep these ideas apart in your reporting and in anything you send to a platform." },
      { kind: "h2", text: "Why this matters for budget" },
      { kind: "p", text: "Because spend is lost whether or not it is later credited, the working goal is to reduce what reaches you in the first place and to find the concentrated sources. A free estimate of what a given suspicious-click share could mean in money is in the budget leakage calculator. It is an illustration based on your own assumptions, not a verified loss." },
    ],
    related: [
      { label: "Ad budget leakage calculator", to: "/tools/ad-budget-leakage-calculator" },
      { label: "How to detect click fraud", to: "/blog/how-to-detect-click-fraud" },
      { label: "What is a datacenter IP?", to: "/blog/what-is-a-datacenter-ip" },
    ],
  },

  {
    slug: "detect-automated-website-visitors",
    title: "How to detect automated website visitors without blocking real people",
    description:
      "The signals that separate bots from people, why no single signal is enough, and how to respond in steps that keep false positives low.",
    date: "2026-12-06",
    readMinutes: 8,
    tag: "Detection",
    blocks: [
      { kind: "p", text: "Detecting an automated visitor is easy when it announces itself and hard when it does not. The real work is in the middle: visitors that look mostly human, and real people who look slightly odd. This article lays out the signals, the way to weigh them and the order in which to respond." },
      { kind: "h2", text: "Signals, from cheapest to hardest to fake" },
      { kind: "table", head: ["Signal", "What it tells you"], rows: [
        ["User agent", "The easiest to read and the easiest to fake. A declared tool such as a scripting library is a strong sign; an ordinary browser string proves nothing."],
        ["Missing or odd request headers", "Real browsers send a typical set in a typical order. Scripts often do not."],
        ["JavaScript behaviour", "Headless browsers and automation frameworks leave traces, such as the webdriver flag or missing browser features."],
        ["TLS fingerprint (JA3 / JA4)", "The way a client sets up an encrypted connection is hard to disguise. A browser that claims to be Chrome but connects like a scripting library is telling on itself."],
        ["IP reputation and type", "Datacenter and hosting addresses are not where people browse from, though real people on VPNs share them."],
        ["Request rate and timing", "Humans are slow and irregular. Machines often are not."],
        ["Behaviour on the page", "Mouse movement, scrolling, keystrokes and time to first interaction. A page view with no interaction at all is common for bots and for people who left at once."],
      ] },
      { kind: "h2", text: "Why you need several signals, not one" },
      { kind: "p", text: "Every signal above has an innocent explanation. Privacy-focused browsers hide fingerprints. Corporate proxies concentrate many people behind one address. Screen reader users interact differently. Link-preview bots fetch your page when someone shares it. A system that blocks on any single signal will turn away real customers. A system that adds up several independent signals, and shows its reasoning, can be tuned." },
      { kind: "note", text: "Do not treat every VPN, proxy or datacenter address as hostile. Use them as evidence to be weighed, not as a verdict." },
      { kind: "h2", text: "Client-side and server-side detection" },
      { kind: "ul", items: [
        "Client-side detection runs JavaScript in the visitor's browser. It sees behaviour, but a bot that never runs JavaScript never triggers it.",
        "Server-side detection looks at the request itself before the page loads: headers, address, connection. It sees automation that skips JavaScript, but sees no behaviour.",
        "Using both covers more ground than either alone.",
      ] },
      { kind: "h2", text: "Respond in steps" },
      { kind: "ol", items: [
        "Observe first. Score visits and log them without acting, so you can see what a rule would catch and review it for mistakes.",
        "Tag. Mark suspicious visits so they can be excluded from reports and analysed, without changing what the visitor sees.",
        "Challenge or redirect the uncertain middle. A light check or a different destination costs a real person little.",
        "Block only high-confidence cases, and keep a list of addresses and visitors you always allow.",
        "Review regularly. The false positives you catch in review are what let you tighten rules safely.",
      ] },
      { kind: "h2", text: "Always let the good bots through" },
      { kind: "p", text: "Search engine and ad-review crawlers must see the same page a person sees. Blocking them can harm your search presence and your ad approvals, and showing them something different is cloaking, which ad platforms prohibit. Identify them properly, by reverse DNS verification rather than by trusting a user-agent string, and let them through." },
    ],
    related: [
      { label: "TLS fingerprinting (JA3 and JA4) explained", to: "/blog/ja3-ja4-tls-fingerprinting-explained" },
      { label: "What is a datacenter IP?", to: "/blog/what-is-a-datacenter-ip" },
      { label: "Free bot exposure check", to: "/bot-check" },
    ],
  },

  {
    slug: "measure-website-traffic-quality",
    title: "How to measure website traffic quality (and compare sources fairly)",
    description:
      "Which metrics actually describe traffic quality, how to compare sources without being fooled by small numbers, and a simple scorecard you can build in a spreadsheet.",
    date: "2026-12-06",
    readMinutes: 7,
    tag: "Analytics",
    blocks: [
      { kind: "p", text: "\"Traffic quality\" gets used loosely. It helps to pin it down: quality means the share of a source's visits that behave like interested people. That is measurable, and comparing it across sources is how you decide where the next pound or dollar should go." },
      { kind: "h2", text: "The metrics worth tracking" },
      { kind: "table", head: ["Metric", "How to read it"], rows: [
        ["Engagement time", "Time actually spent on the page, not time between page loads. Very short averages from a paid source are a warning."],
        ["Pages or events per session", "Did they look around, click, scroll? Zero interaction is common for bots and for accidental clicks."],
        ["Instant exits", "Share of sessions of about a second or less. Some is normal; a high share from one source is not."],
        ["Conversion rate by source", "Meaningful once volume is large enough. It is the metric closest to money."],
        ["Revenue or value per visitor", "The honest comparison between a cheap source and an expensive one."],
        ["Share of visits flagged as likely automated", "Needs a detection tool or a careful manual check. The most direct measure of the problem this site is about."],
        ["Geography versus your targeting", "Visits from places you do not serve point at misconfiguration or at something else."],
      ] },
      { kind: "h2", text: "Compare sources fairly" },
      { kind: "ul", items: [
        "Use the same date range and device mix for each source, or the comparison is not like for like.",
        "Wait for volume. A source with 40 visits and 2 conversions has not told you its conversion rate; it has told you almost nothing.",
        "Separate paid from organic. Paid traffic is the one you are paying for, and the one worth auditing.",
        "Look at cost per engaged visit, not only cost per click. A cheap click that never engages is not cheap.",
      ] },
      { kind: "h2", text: "Build a one-page scorecard" },
      { kind: "ol", items: [
        "List your sources or campaigns down the side.",
        "Across the top: visits, cost, engagement time, instant-exit share, conversion rate, value per visit.",
        "Mark any source whose engagement or exit share is far from the others and whose volume is large enough to trust.",
        "Review monthly, and keep last month's scorecard so you can see change, not just level.",
      ] },
      { kind: "h2", text: "The effect of bots on your own analytics" },
      { kind: "p", text: "Automated traffic inflates visits and drags down averages, so the same bot that wastes ad spend also corrupts the numbers you use to make decisions. Analytics tools filter known bots to a degree, but not the ones built to look human. If conversion rate is a number you manage to, ask how much of the denominator is not people." },
      { kind: "note", text: "The free traffic quality checker applies several of these measures to a CSV of your visits, in your browser, and shows which rows trip which signals. It is a pattern check, not proof of fraud." },
    ],
    related: [
      { label: "Traffic quality checker (free)", to: "/tools/traffic-quality-checker" },
      { label: "How to detect click fraud", to: "/blog/how-to-detect-click-fraud" },
      { label: "How to tell if your Google Ads traffic is real", to: "/blog/how-to-tell-if-your-google-ads-traffic-is-real" },
    ],
  },

  {
    slug: "how-agencies-protect-client-campaigns",
    title: "How marketing agencies can protect client ad campaigns from invalid traffic",
    description:
      "A practical process for agencies: audit at onboarding, set expectations, keep evidence, report clearly and avoid promising refunds you cannot deliver.",
    date: "2026-12-06",
    readMinutes: 7,
    tag: "Agencies",
    blocks: [
      { kind: "p", text: "Agencies are blamed for poor traffic they did not cause and rarely get credit for the waste they remove. A repeatable process fixes both: it makes invalid traffic something you measure and report, rather than something you argue about when results dip." },
      { kind: "h2", text: "1. Baseline every account at onboarding" },
      { kind: "p", text: "Before changing anything, record the starting position for each client: clicks versus measured sessions, engagement by source, conversion rate by source and the share of visits that look automated. This is what makes later improvement visible, and it protects you if a problem predates your involvement." },
      { kind: "h2", text: "2. Keep each client's data separate" },
      { kind: "p", text: "One workspace per client keeps their sites, campaigns and traffic apart, and lets you give the right people access to the right things. Mixing clients in one account is how data ends up in the wrong report." },
      { kind: "h2", text: "3. Start in monitoring, then act" },
      { kind: "p", text: "Introduce protection in observe-only mode first. For a week or two, record what each rule would have blocked, and review it with the client. This builds trust, catches false positives before any customer is turned away, and gives you real evidence for the decision to switch enforcement on." },
      { kind: "h2", text: "4. Put it on a rhythm" },
      { kind: "table", head: ["Cadence", "What to do"], rows: [
        ["Weekly", "Scan for sudden jumps in flagged traffic or drops in quality, and check any alert the day it arrives."],
        ["Monthly", "Send each client a short report: traffic analysed, share flagged, the sources and campaigns affected and what you changed."],
        ["Quarterly", "Compare against the onboarding baseline and review rules, exclusions and allow-lists."],
      ] },
      { kind: "h2", text: "5. Keep evidence you can hand to a platform" },
      { kind: "p", text: "If you ask an ad platform to look at a pattern, give it dates, campaigns, counts and the signals behind each flagged group. Reports with specifics get a better hearing than complaints. Keep copies, because you may need them again." },
      { kind: "h2", text: "6. Set honest expectations in writing" },
      { kind: "ul", items: [
        "You can reduce and report invalid traffic. You cannot guarantee a refund; platform credits are the platform's decision.",
        "Suspicious is not the same as confirmed fraud, and your reports should say which one they mean.",
        "Some bots look human. No tool catches everything, so report what was detected, not what was prevented in the abstract.",
        "Estimated savings are estimates. Call them that.",
      ] },
      { kind: "h2", text: "7. Use the findings to improve the campaign, not just to block" },
      { kind: "p", text: "A source with a high flagged share is also a source with a poor return. Pausing a bad placement is often worth more than blocking the bots in it, and the same data supports both decisions. Clients value the conversation about where money should move more than a count of bots." },
      { kind: "note", text: "TryNoBot supports the workflow above: a workspace per client, team roles, monitor-only mode, weekly summaries and alerts, and CSV export. White-label reports and per-client billing are not built yet, and we will not claim them until they are." },
    ],
    related: [
      { label: "TryNoBot for agencies", to: "/for-agencies" },
      { label: "How to detect click fraud", to: "/blog/how-to-detect-click-fraud" },
      { label: "Free traffic quality checker", to: "/tools/traffic-quality-checker" },
    ],
  },
];
