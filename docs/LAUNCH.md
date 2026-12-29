# Public launch readiness (issue #7)

Configure these services for your own installation. No Google account, tag, property or DNS record is created by code.

## Owner checklist

1. **Contact.** Set `P12_CONTACT_TO` in your private environment file to the private destination address. Check that
   `P12_RESEND_API_KEY` and `P12_FROM_EMAIL` are set and the sending domain is verified in Resend. Then send one test
   message from `/contact/`. Until it is set, the page says the form isn't open yet.
2. **Analytics.** Pick **one** option:
   - Tag Manager: set `P12_GTM_ID=GTM-…`, and add the GA4 tag inside the container (below);
   - GA4 directly: set `P12_GA4_ID=G-…`.

   If both are set, Tag Manager wins, so page views are never counted twice. Check the privacy page, then turn it on.
3. **Search Console.** Add a Domain property for `project12.example.com`. Prefer verifying with a DNS TXT record; no
   verification file is needed in the repo. Submit `https://project12.example.com/sitemap.xml`, then use URL Inspection
   on `/`, `/program/` and `/exercises/`.
4. **Base URL.** Set `P12_PUBLIC_BASE_URL=https://project12.example.com`. Canonical links, the sitemap and social
   cards use it. Send any `www.` or alternate host to that one origin in your reverse proxy; the app does not redirect
   hosts itself.
5. **Private beta smoke test:**
   - On a phone, signed out: home shows the analytics question. "No thanks" loads nothing; "Allow" loads the tag.
   - Signed in: no question and no tag on any page.
   - `/robots.txt` and `/sitemap.xml` list only public pages.
   - The contact form delivers.

## What loads where (enforced in `core/launch.py`, tested in `tests/test_launch.py`)

| Page | Indexable | Analytics (after "Allow") |
|---|---|---|
| Home, program, exercise library and detail, equipment, privacy, safety | yes (canonical, description, Open Graph) | yes, anonymous visitors only |
| Contact | yes | **never** (it holds a form) |
| Sign-up, sign-in, reset, verify, analytics choice, everything under `/app/`, `/api/`, `/admin/` | no (`X-Robots-Tag: noindex`, robots.txt) | **never** |
| Any page while signed in | (as above) | **never** |

The choice is stored in a first-party cookie `p12_analytics` (`granted` or `denied`, 180 days). "Don't allow" also
deletes Google's `_ga*` cookies on this domain. The site works the same either way.

The Content-Security-Policy adds Google's origins only to a response that actually loads the tag:
- `script-src https://*.googletagmanager.com`;
- `img-src https://*.google-analytics.com https://*.googletagmanager.com`;
- `connect-src https://*.google-analytics.com https://*.analytics.google.com https://*.googletagmanager.com`.

These are taken from Google's published CSP guidance for Tag Manager and GA4. **Not checked live:** this sandbox cannot
reach Google, so confirm in Tag Assistant once IDs exist. Custom HTML tags in GTM would be blocked by the CSP. Use only
the built-in Google tag and GA4 event tags.

## What is sent

`static/project12/js/analytics.js` sends **origin + path only**: never a query string or fragment, and only the origin
of an external referrer. It sends no form values, account data, workout data or health data. Google signals and ad
personalization are off.

| Event | Fired by |
|---|---|
| page view | each public page, after consent |
| `cta_signup` | any "Start" / "Start training" link (the click, not the sign-up) |
| `nav_program`, `nav_exercises`, `nav_equipment` | header navigation |
| `library_exercise` | an exercise opened from the library |
| `contact_click` | footer "Contact and sponsorship" |

### Tag Manager set-up (if GTM)

- Container name: "Project12 web".
- Data Layer Variables `p12_page_location` and `p12_page_referrer`.
- A **Google Analytics / Google tag** with your `G-…` measurement ID:
  - fields `page_location = {{p12_page_location}}` and `page_referrer = {{p12_page_referrer}}`;
  - `allow_google_signals = false` and `allow_ad_personalization_signals = false`;
  - trigger: Initialization – All Pages.
- One **GA4 Event** tag with event name `{{Event}}`, on a Custom Event trigger matching
  `^(cta_signup|nav_program|nav_exercises|nav_equipment|library_exercise|contact_click)$` (regex).

### In the GA4 property

- Admin → Data streams → Enhanced measurement: turn **off** form interactions, site search and
  "page changes based on browser history events". Keep scrolls and outbound clicks only if wanted.
- Admin → Data collection: leave Google signals **off**.
- Data retention: 2 months.

**Verify:** use Tag Assistant / DebugView with your own browser after pressing "Allow". You should see page views with
no query strings and the events above, and nothing on `/contact/` or any signed-in page.

## Contact form

Fields: name, email, topic (general / feedback / sponsorship or partnership / technical problem), message, plus optional
organization and website.

- The form asks people not to send health details.
- Protection: CSRF, length limits, a hidden honeypot, and rate limits of 5 per hour per IP and 3 per hour per email.
- Email goes out through the existing Resend set-up:
  - fixed sender and a fixed subject naming the topic;
  - the visitor's address only as a validated Reply-To.
- **Messages are not stored.** If sending fails, the visitor sees that, and their text stays in the form.

## Social card and structured data

- `static/project12/img/og-card.png`: 1200×630, made from the brand mark and the existing Today screenshot.
- Home carries a `WebSite` JSON-LD block. No ratings, testimonials or claims.


## Example launch copy

- **Home description:** "A free fitness and wellness app for adults 45 and over. Start with a gradual pull-up program,
  then add meals, supplements and health tracking if you want them."
- **Possible announcement line:** "Project12 is a free strength program for men and women over 45 who want to work
  toward strict pull-ups at a sustainable pace. Twelve is the goal, not a promise or a deadline."

The home page lists every feature in five groups (`core/features.py`, #49). A feature behind a server switch reads "Coming
soon" there until this installation turns it on. When a feature is added, add it there with its switch.

With `P12_OWN_PROGRAM=1` (#66) the home page leads with "My goal. Your program." and two ways to start, with its own description and
social card (`og-card-own.png`). With it off, the page says nothing about it. `P12_SHARED_PROGRAMS` only changes the label of that feature.

In announcements, only mention what the live home page doesn't mark "Coming soon".
