/** Audience pages: one per kind of advertiser, each in that advertiser's words.
 *
 *  Rules for everything in here, because these pages rank for people deciding
 *  whether to trust us:
 *   - A feature appears only if it exists in the product today. Where the honest
 *     answer is "no", the page says so in `limits`, which every page must have.
 *   - No statistic, savings figure or customer result. None of them is ours to
 *     state until it can be shown.
 *   - Suspicious is never called fraud. Estimates are called estimates.
 *   - Facts about an ad platform's behaviour are hedged and point at the
 *     platform's own documentation, because they change.
 */

export interface Solution {
  /** URL segment, e.g. "for-google-ads" → /for-google-ads. */
  slug: string;
  /** Short name used in links and breadcrumbs. */
  name: string;
  /** <title> (brand suffix is added by the page). */
  title: string;
  /** Meta description. */
  description: string;
  eyebrow: string;
  h1: string;
  sub: string;
  problems: { title: string; desc: string }[];
  helps: { title: string; desc: string }[];
  /** What it does NOT do. Required: an honest limits section is the point. */
  limits: string[];
  steps: string[];
  faqs: { q: string; a: string }[];
  related: { label: string; to: string }[];
}

export const SOLUTIONS: Solution[] = [
  {
    slug: "for-google-ads",
    name: "Google Ads advertisers",
    title: "Click fraud and bot protection for Google Ads",
    description:
      "See which Google Ads visits look automated and why, tie flagged traffic to the campaign it came from, and review IP exclusions before anything is blocked. Free to start.",
    eyebrow: "For Google Ads",
    h1: "Find out which of your Google Ads clicks are not people",
    sub: "Every visit is scored with the signals behind the score, matched to the campaign that paid for it, and reviewed before any IP exclusion is sent to Google.",
    problems: [
      { title: "Google's filter is not your whole picture", desc: "Google filters invalid clicks itself and may credit some it finds later, but it cannot see what happens on your site afterwards. You can." },
      { title: "You cannot tell where bad traffic comes from", desc: "Clicks look the same in a report. Without per-visit scoring there is no way to say which campaign, network or country the weak traffic sits in." },
      { title: "Exclusions are blunt and limited", desc: "IP exclusions in Google Ads are set per campaign and capped, so each one has to be worth its place on the list." },
    ],
    helps: [
      { title: "Paid clicks recognised automatically", desc: "Visits carrying a Google click identifier (gclid, gbraid, wbraid) are counted as paid clicks, once per session, so you see how many of the clicks you paid for looked automated." },
      { title: "Matched to the real campaign", desc: "Add Google's ValueTrack campaign ID to your final URL suffix once and each visit arrives tagged with the numeric campaign it belongs to." },
      { title: "A score and a reason for every visit", desc: "0 to 100 risk, a Low to Critical band and the list of signals behind it. You can see why a visit was flagged, not just that it was." },
      { title: "Exclusion suggestions you approve", desc: "Connect your Google Ads account and review IP exclusion suggestions per campaign. Nothing is sent until you approve it, and the sync is logged." },
      { title: "Monitor before you block", desc: "Run in monitor-only mode to see what each rule would have caught, with no visitor turned away, then turn enforcement on when it looks right." },
      { title: "Google's own crawlers are never blocked", desc: "Verified Google crawlers and ad-review bots see the same page as a person. Hiding your page from them is cloaking and puts your account at risk." },
    ],
    limits: [
      "We cannot make Google credit you. Whether an invalid click is refunded is Google's decision.",
      "A flagged visit is suspicious, not proven fraud. VPNs, shared offices and privacy browsers are weighed, not condemned.",
      "Some bots look human, and no detection catches everything.",
      "IP exclusions only help against addresses that repeat, and the list is capped per campaign.",
      "Syncing exclusions needs your Google Ads account connected and the relevant permissions. Check the setup guide for what your account needs.",
      "Dollar figures are estimates built from your own average cost per click. They are not verified savings.",
    ],
    steps: [
      "Create an account and add your website. The 7-day trial needs no card.",
      "Paste the one-line tracking snippet before </head> and press Verify. We read your page to confirm it is installed.",
      "Add the campaign ID suffix to your Google Ads final URL so visits are matched to campaigns.",
      "Leave rules in monitor-only mode for a week and read the weekly report.",
      "Connect Google Ads if you want to review exclusion suggestions, then turn enforcement on if you choose to.",
    ],
    faqs: [
      { q: "Does TryNoBot get my Google Ads clicks refunded?", a: "No. We show which visits look automated and why, with evidence you can bring to Google. Whether anything is credited is Google's decision, and we never claim that money was recovered." },
      { q: "Can it exclude IP addresses in Google Ads for me?", a: "It can suggest exclusions per campaign and, once you connect your account and approve them, send the supported ones to Google. Exclusions are per campaign and limited in number, so only addresses that clearly repeat are worth using." },
      { q: "Will it block Googlebot or Google's ad reviewers?", a: "No. Verified Google crawlers and ad-review bots are let through and see the same page as everyone else, because showing them something different would be cloaking." },
      { q: "How do I know the traffic really came from Google Ads?", a: "A Google click identifier on the landing URL is near-conclusive, and a paid utm_medium is weaker evidence. Visits are counted as paid clicks once per session using these." },
    ],
    related: [
      { label: "How to tell if your Google Ads traffic is real", to: "/blog/how-to-tell-if-your-google-ads-traffic-is-real" },
      { label: "How to detect click fraud", to: "/blog/how-to-detect-click-fraud" },
      { label: "Ad budget leakage calculator", to: "/tools/ad-budget-leakage-calculator" },
    ],
  },

  {
    slug: "for-meta-ads",
    name: "Meta Ads advertisers",
    title: "Traffic quality checks for Facebook and Instagram ads",
    description:
      "Compare what Meta reports with what really arrives on your site, see engagement and risk by campaign and placement, and decide what to do with the visits that look automated.",
    eyebrow: "For Meta Ads",
    h1: "See what your Facebook and Instagram ads traffic does once it lands",
    sub: "Meta reports clicks. Your site sees behaviour. TryNoBot scores every visit on your side and groups it by the campaign you tagged, so weak traffic has a name and a place.",
    problems: [
      { title: "Clicks and visits do not match", desc: "Link clicks and landing page views never agree exactly, and it is hard to tell ordinary loss from low-quality placements." },
      { title: "No IP controls in the platform", desc: "Meta does not offer the kind of per-address exclusion Google does, so the levers are placements, audiences and your own site." },
      { title: "Hard to separate paid from organic", desc: "A click parameter on a link does not prove an ad was paid for, so untagged traffic gets mixed together." },
    ],
    helps: [
      { title: "Every visit scored on your site", desc: "A 0 to 100 risk score, a Low to Critical band and the signals behind each, so a placement with a lot of near-instant exits can be seen and proved." },
      { title: "Grouped by the campaign you tagged", desc: "Tag ads with utm_source, utm_medium=paid_social and a campaign name, and traffic quality is broken down by campaign and source." },
      { title: "Rules for your own pages", desc: "Block, redirect, tag or review visitors that score badly on your site, and run in monitor-only mode first to check for false positives." },
      { title: "Weekly report and spike alerts", desc: "A Monday summary of quality and flagged visits, plus an alert when flagged traffic jumps, so you do not have to remember to look." },
      { title: "Check a file before you commit", desc: "The free traffic quality checker analyses an export of your visits in your browser and nothing is uploaded." },
    ],
    limits: [
      "TryNoBot cannot stop a click on Meta from being billed. It scores and handles visitors once they reach your site.",
      "We do not currently connect to the Meta Marketing API. Campaign breakdowns rely on the UTM tags you add.",
      "Meta traffic is treated as paid only when it carries a paid utm_medium such as paid_social or cpc. The fbclid parameter is deliberately not used, because it also appears on organic shares.",
      "A flagged visit is suspicious, not proven fraud, and some bots look human.",
    ],
    steps: [
      "Add UTM parameters to every ad, with utm_medium set to a paid value such as paid_social.",
      "Install the tracking snippet on your landing pages and verify it.",
      "Watch traffic by campaign for a week in monitor-only mode.",
      "Pause or exclude the placements that stay poor, and use rules for what still reaches your site.",
    ],
    faqs: [
      { q: "Does it block fake Facebook ad clicks?", a: "Not at Facebook. It cannot stop Meta billing a click. It scores the visit when it reaches your site and applies your rules there, so you can block, redirect or tag it and keep it out of your reporting." },
      { q: "Do I need to connect my Meta ad account?", a: "No. Campaign breakdowns come from the UTM tags on your ad URLs. There is no Meta account connection today." },
      { q: "Why is fbclid not used to count paid clicks?", a: "Facebook also appends it to organic shares, so using it would count free traffic as paid. We use a paid utm_medium instead." },
      { q: "What should I look at first?", a: "Compare link clicks with landing page views by placement in Ads Manager, then compare engagement by the same slices on your site." },
    ],
    related: [
      { label: "How to investigate suspicious Facebook ads traffic", to: "/blog/investigate-suspicious-facebook-ads-traffic" },
      { label: "Traffic quality checker (free)", to: "/tools/traffic-quality-checker" },
      { label: "What are invalid ad clicks?", to: "/blog/what-are-invalid-ad-clicks" },
    ],
  },

  {
    slug: "for-affiliate-marketers",
    name: "Affiliate marketers",
    title: "Traffic quality and bot protection for affiliate marketers",
    description:
      "Know which traffic sources send real people, put bot scoring in front of your links and compare sources by what visitors actually do. Free to start.",
    eyebrow: "For affiliate marketers",
    h1: "Pay only for sources that send people",
    sub: "Score every click on your links, see which sources produce automated or low-quality visits, and put your spend where visitors actually engage and convert.",
    problems: [
      { title: "Sources you cannot audit", desc: "Many traffic sources report clicks and little else, so a bad source looks the same as a good one until the numbers have already hurt." },
      { title: "Bot clicks on links", desc: "Automated clicks on tracking and redirect links add to your costs and distort your conversion rate without a single sale." },
      { title: "Weak evidence in disputes", desc: "Asking a network or traffic vendor to review a source goes nowhere without specific counts and dates." },
    ],
    helps: [
      { title: "Scored smart links", desc: "Create short links that score each click, route it by your rules and log the click with the reasons behind the score." },
      { title: "Compare sources by quality", desc: "Break traffic down by source, campaign and country and see the flagged share beside conversions." },
      { title: "A human check where you want one", desc: "Add a light human-confirmation step to a link, so automated clicks do not reach the offer." },
      { title: "Record conversions", desc: "Send conversions through the API so traffic quality sits beside outcomes." },
      { title: "Evidence you can send", desc: "Export report data as CSV by source or campaign for a dispute or a renewal discussion." },
    ],
    limits: [
      "We never help hide what your page shows from an ad network or reviewer. Review crawlers are let through and see what a person sees, and you should follow each network's terms.",
      "A flagged click is suspicious, not proven fraud.",
      "We cannot make a traffic vendor or network refund you.",
      "Some bots look human, so a source can still hide a share of poor traffic.",
    ],
    steps: [
      "Create a smart link for each source or campaign you want to compare.",
      "Run it in monitor mode for a week and read the click log.",
      "Compare flagged share and conversions by source.",
      "Drop or renegotiate the sources that stay poor, and add rules for the rest.",
    ],
    faqs: [
      { q: "Can I use it to hide my page from a network's reviewers?", a: "No. Verified crawlers and ad-review bots are let through and see exactly what people see. Showing reviewers something different is cloaking, which networks prohibit." },
      { q: "Does it work with my affiliate network?", a: "TryNoBot sits in front of your own links and pages and scores the visits you receive. It is not an integration with a particular network." },
      { q: "How do I know a source is bad?", a: "Look at the flagged share, engagement and conversion rate for that source with enough volume to trust, and compare it with your others. A file check or the dashboard both show this." },
    ],
    related: [
      { label: "Traffic quality checker (free)", to: "/tools/traffic-quality-checker" },
      { label: "How to measure website traffic quality", to: "/blog/measure-website-traffic-quality" },
      { label: "How to detect automated website visitors", to: "/blog/detect-automated-website-visitors" },
    ],
  },

  {
    slug: "for-ecommerce",
    name: "E-commerce businesses",
    title: "Bot and invalid traffic protection for online stores",
    description:
      "Keep bots out of your ad-driven store traffic, see revenue per visitor by source and spot the campaigns that bring visits without buyers. Free to start.",
    eyebrow: "For e-commerce",
    h1: "Know which ad traffic can actually buy",
    sub: "Score every store visit, compare sources by revenue per visitor, and find the campaigns bringing visits without buyers before the next budget round.",
    problems: [
      { title: "Cheap traffic that never buys", desc: "A source can look inexpensive per click and still cost you money if its visitors never reach the cart." },
      { title: "Bots distort your numbers", desc: "Automated visits drag down conversion rate and muddy product and campaign decisions." },
      { title: "Hard to compare channels fairly", desc: "Different sources report in different ways, so quality is compared by feel." },
    ],
    helps: [
      { title: "Risk score on every visit", desc: "A 0 to 100 score with the reasons, so flagged visits can be kept out of the numbers you plan from." },
      { title: "Revenue by source", desc: "Record conversions with revenue and compare value per visitor across campaigns and sources." },
      { title: "Alerts when quality drops", desc: "An alert when flagged traffic spikes or quality falls, and a weekly summary, so a bad week is not found a month later." },
      { title: "Rules by page or source", desc: "Tag, redirect or block visitors on specific pages, after a monitor-only trial to check for false positives." },
      { title: "Works with your storefront", desc: "Add one script tag to the head of your theme or template, on any platform that lets you edit it." },
    ],
    limits: [
      "TryNoBot is not a payment-fraud product. It does not review cards, orders or chargebacks.",
      "It does not integrate with a specific storefront platform: you add a script tag.",
      "A flagged visit is suspicious, not proven fraud, and some bots look human.",
      "Estimated exposure is an estimate from your own cost per click.",
    ],
    steps: [
      "Add the tracking snippet to your store's head and verify it.",
      "Send conversions with revenue so value per visitor can be compared.",
      "Watch quality by campaign in monitor-only mode for a week.",
      "Cut or cap the sources that bring visits without buyers, and add rules for what remains.",
    ],
    faqs: [
      { q: "Does it stop card testing or checkout fraud?", a: "It is not a payment-fraud tool. It can score visits and, if you call the decision API from your server, help you decide what to do with a request, but it does not review payments or orders." },
      { q: "Will it work with Shopify, WooCommerce or other platforms?", a: "It needs one script tag in your page head, so it works wherever you can add that. There is no platform-specific plugin." },
      { q: "Will it slow my store?", a: "The tracking snippet is a single script. We make no speed claim; measure your own pages before and after." },
    ],
    related: [
      { label: "How to measure website traffic quality", to: "/blog/measure-website-traffic-quality" },
      { label: "Ad budget leakage calculator", to: "/tools/ad-budget-leakage-calculator" },
      { label: "What are invalid ad clicks?", to: "/blog/what-are-invalid-ad-clicks" },
    ],
  },

  {
    slug: "for-lead-generation",
    name: "Lead-generation companies",
    title: "Stop bots and fake submissions on lead-generation forms",
    description:
      "Score visitors before they reach your forms, see which sources send automated submissions and check a request server-side before you store or sell a lead.",
    eyebrow: "For lead generation",
    h1: "Make sure the leads you sell came from people",
    sub: "Score every visitor, find the sources that send automated or low-quality submissions, and check a request on your server before a lead is stored or passed on.",
    problems: [
      { title: "Fake leads cost twice", desc: "You pay for the click, and then you pay again in returns, disputes and a buyer who stops trusting your lists." },
      { title: "No way to trace a bad lead", desc: "A junk submission carries no record of how its visitor behaved or where it came from." },
      { title: "Blocking too hard loses real leads", desc: "Rules that are too tight turn away the very people you paid to reach." },
    ],
    helps: [
      { title: "A score for each visitor", desc: "Behaviour, network and device signals combined into a 0 to 100 score with the reasons, available beside the lead." },
      { title: "Check on your server", desc: "Call the decision API from your form handler to get a verdict before you store or pass on a submission." },
      { title: "Trace it to a source", desc: "Break flagged visits down by source and campaign so you can renegotiate or drop the worst ones." },
      { title: "Monitor-only first", desc: "See what rules would have caught before any submission is refused." },
      { title: "Alerts when a form is hit", desc: "An alert when flagged traffic spikes, so you notice a bot run the same day." },
    ],
    limits: [
      "TryNoBot scores visitors. It does not verify a person's email, phone number or identity.",
      "A flagged visit is suspicious, not proven fraud. Review before refusing leads you have paid for.",
      "Some bots look human, and no scoring is perfect.",
      "The server-side check is an integration you build into your own form handler.",
    ],
    steps: [
      "Add the tracking snippet to the pages that hold your forms.",
      "Watch flagged traffic by source in monitor-only mode.",
      "Add the server-side check to your form handler and decide what to do with each verdict.",
      "Review borderline cases for a few weeks before tightening anything.",
    ],
    faqs: [
      { q: "Can it tell me a lead is fake?", a: "It can tell you that the visitor who submitted it looked automated or low quality, and why. It does not verify that the contact details belong to a real person." },
      { q: "How do I use the server-side check?", a: "Your form handler calls the decision API with the request details and receives a verdict and score, which you then use to accept, hold or reject the submission." },
      { q: "Will it block real leads?", a: "It can if rules are tight. That is why monitor-only mode exists: see what would be refused before refusing anyone, and review the borderline cases." },
    ],
    related: [
      { label: "How to detect automated website visitors", to: "/blog/detect-automated-website-visitors" },
      { label: "Docs and API", to: "/docs" },
      { label: "Click fraud risk checker (free)", to: "/tools/click-fraud-risk-checker" },
    ],
  },
];

export const solutionBySlug = (slug: string) => SOLUTIONS.find((s) => s.slug === slug);
