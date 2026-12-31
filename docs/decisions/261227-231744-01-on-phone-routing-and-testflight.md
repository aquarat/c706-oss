# Route on the phone with embedded Valhalla; CI builds routing tiles and map packs together; TestFlight via a shared release template

- Status: proposed (on-phone routing replaced for destinations by 261230-114000-117-destinations-rerouting-crow-flies-and-cues.md; the monthly rebuild superseded by 261230-133000-138-packs-regenerated-every-six-months.md)
- Decided by: agent (companion study, follow-up)
- Date: 2026-12-27

## Context

The owner wants no dedicated routing server if feasible (261227-231103-01). They asked whether
Valhalla's routing can run inside the iPhone app on downloaded regions, whether that downloader
could also feed the device's map packs, and whether parts of Valhalla's code or logic could be
reused. They also chose TestFlight, set up like their other iOS projects. Details and sources
are in `docs/design/companion-app.md`, sections 8 and 9. This refines 261227-225652-01, which
proposed a self-hosted Valhalla server.

## Decision (proposed default)

- **Routing runs on the phone** with Valhalla through the valhalla-mobile Swift package (MIT;
  offline `route`, `trace_route`, `height`). The share extension routes only if it fits the
  extension's memory limit; otherwise it hands the job to the app.
- **Middle options are not taken now:**
  - (a) Linking our own subset of Valhalla's C++ saves little over valhalla-mobile. It stays
    the fallback if that project stalls (1–2 weeks).
  - (b) A Swift reimplementation on our own graph would take 3–4 months, with cue quality as
    the main risk. Revisit it only if on-device rejoin routing on the C706 is pursued, which
    would need such a graph anyway.
  - (c) OsmAnd (GPLv3 with an app-store permission clause), Organic Maps/CoMaps (routing
    cannot be separated from their core), GraphHopper and BRouter (Java, no maintained iOS
    build) are rejected.
- **One monthly CI job on a Linux arm64 runner** takes one merged Geofabrik extract per covered
  area. From it the job builds both the Valhalla tiles (pinned to the same Valhalla version as
  the app, with elevation, split into download regions by tile id) and the device region
  packs. It writes one catalogue for both and uploads everything to a static HTTPS host.
- **Neither the phone nor the device translates or relays the other's data.** The phone
  downloads routing tiles. The device downloads its own packs over Wi-Fi after the app sends
  `maps.want`. The app's region picker is shared; the bytes are not.
- **TestFlight:**
  - XcodeGen project in `ios/`;
  - a shared release template copied into the repository and its CI workflows (a macOS
    runner, upload from `main` on manual dispatch);
  - the signing secrets and the `TEAM_ID` variable, provisioned by the owner;
  - multi-target signing (app plus share extension with an App Group) added to the template
    first, following an earlier app's signing script;
  - the Valhalla xcframework built in its own workflow and pinned by SHA-256.

## Why

A phone-side router removes a public server, its TLS and its monitoring. The work is about two
to three weeks, against the setup and upkeep of a server. Building tiles on the phone is not
feasible: a 2.1 GB extract for Great Britain, data tools in the app, several GB of RAM and
iOS background limits. Translating packs on the phone would need a second data source,
because Valhalla tiles hold no basemap content. Getting a pack to the device that way would
take over an hour per 100 MB over BLE, while the device fetches it in minutes over Wi-Fi.

## Consequences

- Still needed: a static file host (anonymous or token reads, range requests), a few GB for
  Britain and about 40 GB for Europe. Building Europe in a 16 GiB job is marginal, so start
  with the countries ridden.
- OSM attribution in the app and on the device. Routing tiles and packs are ODbL produced
  works.
- The app's licence stays open. Every recommended component is MIT or permissive. Keep
  third-party GPL code out of the app.
- Repository secrets reach workflows on every branch, so push access means signing access.
  The owner decides whether the app lives in this repository or in its own.
- Owner steps:
  - register the App IDs (app and `.share`) with App Groups;
  - create the app record and an internal TestFlight group;
  - provision the repository;
  - pick the static host;
  - Strava credentials later as CI secrets (`STRAVA_CLIENT_ID` and `STRAVA_CLIENT_SECRET`
    if compiled into the app).
