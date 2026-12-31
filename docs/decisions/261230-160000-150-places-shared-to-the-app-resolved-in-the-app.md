# Places shared to the app: kept by the extension, resolved in the app, and the requests that causes

- Status: accepted
- Decided by: agent (iOS destinations, branch `ios-destinations`), within the owner's flow of
  261230-114000-117 and the task's rules (2026-12-30: follow short-link redirects with no API
  key and no Google API, prefer the place's own position to the map's centre, geocode with
  `CLGeocoder` when only a name comes out, keep what does not resolve, no third-party
  requests but the shared link itself and Apple's geocoder)
- Date: 2026-12-30

## Context

The owner shares a place from Google Maps to the phone app; the C706 routes
(261230-114000-117, link operations 261230-135000-130). routing.md's "The phone side" was a
design. Google documents none of its share forms and a first spike on real shares has not
been done; the share extension has little memory and time and no Bluetooth
(261229-082555-53).

## Decision

- **The extension only keeps the share.** It reads the links, the texts (plain text, a vCard
  as text, the share's own text) and a map item (as `name` and `geo:lat,lon`), decides with
  `PlaceLinks.isPlaceShare` whether this is a place (a map link or `geo:` URI, a vCard, a
  position written out, or text without any link) or a route share as before, and stores a
  place as it came in `<App Group>/Destinations/<uuid>.json` (`DestinationStore`, the
  RouteInbox's layout: the extension only adds, the app updates and removes). Activation
  rule: `public.plain-text`, `public.vcard` and `com.apple.mapkit.map-item` added.
- **The app resolves** (`C706Sync.PlaceLinks`, pure, and `PlaceResolver`), in this order:
  the links themselves; a position in the text or a vCard; short links and Google place
  links without a position, followed one redirect at a time with each address read like a
  link and the final page's text searched; Apple's geocoder on the name and address; the
  centre of the map the link shows. The place's own position (`!3d!4d`, `q=lat,lon`, `ll=`,
  `coordinate=`, `geo:`) always wins over the map's centre (`@lat,lon`, `sll=`, `center=`).
- **A position that is not the place's own is confirmed by the rider**: one from the
  geocoder or the map's centre waits with the position and how it was found shown as text
  and "Send to the C706". A geocoder match more than 50 km from the map's centre is not
  taken.
- **Requests:** only HTTPS GETs to the shared link's host and the map sites it redirects to
  (`maps.app.goo.gl`, `goo.gl/maps`, Google Maps hosts, `maps.apple`, `maps.apple.com`),
  without cookies, at most 6 redirects and 3 MiB; Google's consent page is not loaded, its
  `continue` link is read; a redirect to any other site ends the following. Then at most
  one `CLGeocoder` request with the place's name and address. None of either when the link
  or the text carries the position. No map tiles, no search, no Google API, no key, no
  analytics; the phone's own position is not used.
- **What does not resolve stays** as an entry with the reason in plain words and "Try
  again".

## Why

- Parsing in the Swift package runs on Linux with a table of examples and a fake fetcher and
  geocoder, so the undocumented forms can be corrected from real shares by adding rows.
- Keeping the extension to a file write is the existing pattern and avoids network work in
  a process iOS may end after a few seconds.
- A wrong destination costs the rider a look at the preview on the C706; still, a position
  the app only guessed should not start a search on the device unasked.

## Consequences

- routing.md's confirmation map is not built: showing a map would load Apple's map tiles,
  a third kind of request. The position is confirmed as text.
- The geocoder is not biased to the phone's position (the app asks for no location
  permission), only to the map's centre from the link.
- A place shared while the app is not running goes when the rider opens the app or the C706
  next connects: an extension cannot open its app.
- Not verified on an iPhone: the item providers Google Maps and Apple Maps really hand over,
  the redirect targets of real short links, Google's page markup (ios-app.md, "What is not
  verified").
