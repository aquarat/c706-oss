# Strava route links load through strava.com's web GPX export in an in-app web view

- Status: accepted
- Decided by: agent (iOS route links, branch ios-route-links), on the owner's request (2026-12-29):
  "could you make the plus button on the routes tab in the ios app present a menu which prompt
  the user to either enter a url to a strava route for loading or load from a gpx file
  (assuming this works without a strava key)." The approach (the website's export, no API) was
  agreed with the owner's coordinating agent.
- Date: 2026-12-29

## Context

The Strava API client is deferred and the owner does not want a separate Strava API app
(261228-181031-09, 261229-175639-89), so the app has no client id, secret or token. Until now a
Strava route link was only kept with "use Export GPX in Strava" advice (261229-082555-53).
strava.com itself serves a route's GPX at `https://www.strava.com/routes/<id>/export_gpx` to a
signed-in website session; no API key is involved.

## Decision

- The Routes tab's + is a menu: **"Strava route link…"** (a sheet with a link field and a paste
  button) and **"GPX or FIT file…"** (the document picker as before).
- The link is parsed in `C706Sync.RouteLinks`: the first http(s) link in the text (Strava's share
  text works), http made https. Then (`RouteLinkLoader`):
  - `strava.com/routes/<id>` (any strava.com host, `strava://routes/<id>`): the web export.
  - `strava.app.link/<code>`: followed one redirect at a time with `URLSession` (no cookies),
    stopping at the first route id in a redirect (also `strava://routes/<id>`) or, on a landing
    page reached through Strava, in the page text. Not found: the web view opens the short link
    and takes the id from its navigations; it never opens the Strava app.
  - another strava.com page: "This Strava link is not a route."
  - any other link: downloaded (16 MiB cap, at most 8 redirects); bytes that are a GPX (`<gpx`
    in the first 4 KB) or FIT (header) are added like a shared file, under the server's file
    name, the link's last path part or the GPX name; a redirect to a Strava route goes to the
    web export; anything else is kept as a link with the old note.
- The web export runs in a `WKWebView` on the **default (persistent) website data store**, so
  the rider signs in to strava.com once and the session is Strava's own cookie. The policy is
  `C706Sync.StravaExportFlow`: load the export URL; a main-frame file response (attachment, GPX or
  FIT type, XML from `export_gpx`) becomes a `WKDownload`, whose bytes must sniff as GPX or FIT;
  a sign-in page (strava.com `/login`, `/session`… or another host such as Sign in with Apple)
  is shown to the rider, and the first strava.com page after it loads the export again (at most 3
  exports); a strava.com page without a sign-in before it (private, deleted, not shared) or a
  404 ends with a plain message. Other apps' schemes are never opened. The app never reads or
  stores the password and logs nothing.
- A kept Strava link (from the share extension, "Open in", or before this change) shows **"Load
  from Strava"**, which runs the same sheet and replaces the link entry with the file. The
  share extension still only keeps links ("Strava route link kept. Open C706 and tap Load from
  Strava…"): a web sign-in does not fit in an extension.
- Settings, "Strava routes": "Sign out of strava.com" removes strava's website data from the
  app's web view store.

## Why

It needs no Strava key and uses the same export the rider would use in a browser. Doing the
sign-in in a visible web view keeps the credentials with Strava; the persistent store means one
sign-in. Keeping the policy in a pure state machine lets it be tested on Linux without
reaching Strava.

## Consequences

- It depends on strava.com's website: the export URL, its redirect to a sign-in page, the
  attachment response. A change there breaks it with "strava.com did not send a GPX file…";
  the advice to export in Strava and share the file still works.
- Google may refuse its sign-in inside an embedded web view; email and password, or Sign in with
  Apple, are expected to work (untested).
- Whether Strava lets a free account export another athlete's public route as GPX is not known;
  the flow then ends with the "not sent a GPX file" message.
- Not run on an iPhone yet (sign-in, the download, short links).
- Related: 261229-082555-53 (share extension; its "export advice only" part for Strava links is
  extended, not replaced: the advice stays in the note), 261228-181031-09 (API client deferred).
