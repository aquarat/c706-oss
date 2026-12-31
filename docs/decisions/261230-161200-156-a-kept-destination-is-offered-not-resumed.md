# A destination kept over a restart is offered, never resumed by itself

- Status: accepted (confirmed by the owner, 2026-12-30: "Continue to sounds good"; it stays an offer, and question 3 of docs/reviews/261230-fable-review.md is answered)
- Decided by: agent (review fixes, navigation), for the owner to change: question 3 of docs/reviews/261230-fable-review.md is not answered
- Date: 2026-12-30

## Context

Decision 261230-134000-128 kept the destination being guided to in `nav.json` and, after a
restart, found the way again from the first fix and followed it without a preview. Guidance
ends only on arrival (30 m), Cancel or Stop, so a ride that ended 50 m short left the
destination behind. At the next start, days later, the unit took up the old destination by
itself; a route the rider loaded before the first fix was unloaded for it and its `active`
mark cleared (review finding nav-3, reproduced). The reviewer asked the owner whether a kept
destination should expire or ask first. There is no answer yet, and the owner is riding with
the unit.

## Decision

- **A kept destination is an offer** (`Guide.kept`). Nothing is searched, no route is
  unloaded and `nav.status` is `idle` until the rider answers.
- **Asked once per start,** at the navigation core's first tick: stopped with a page showing,
  the question "Continue navigation?" / "To <name>" (C Continue, A No; it closes after 20 s
  without an answer); while riding or with a menu open, the banner "Continue to <name>?" /
  "Tap to answer" with the `nav_ready` tone, whose tap opens the question (also under the
  touch lock). Unanswered, it stays as the first row of Menu > Navigation, "Continue to
  <name>", and is kept for the next start.
- **Continue** (`Guide.resume()`) finds the way again, from the first fix when there is none
  yet, and follows it without a preview, as before; the search shows on the preview screen
  until it is followed. It replaces a loaded route, as any Go does: that is now the rider's
  choice.
- **Forgotten** when the rider says No (`Guide.forget()`), when the phone sends `nav.cancel`,
  when another destination is asked for (`nav.goto`, the map, a recent place, back to start),
  and when the rider loads a route. A resumed destination that is still waiting for its fix
  or being searched is dropped when the rider loads a route (the review's own fix).
- No expiry by age: the device's clock is not trusted before the first fix, and the question
  costs one key press.

## Why

It is the reading of the open question that cannot take a route away from a rider: the unit
never acts on yesterday's destination by itself. A restart in the middle of a ride (a crash,
a flat battery swapped for a power bank) now needs one tap on the banner to get the guidance
back; that is the price.

## For the owner to change

- **Resume by itself when the ride is still the same one** (a ride recovered at this start,
  or less than some minutes since the unit went off): `Guide.tick()` would call `resume()`
  instead of emitting `offer`. Not done: it needs a rule for "the same ride".
- **Expire:** drop `kept` in `Guide._load()` when it is older than N hours (the record would
  need a time; `nav.json` has none for the destination today).
- **Ask every time, also when riding, with the question instead of the banner.**

## Consequences

- After a restart `nav.status` answers `idle` where it answered `waiting`, then `searching`
  and `following`; a `nav` event follows only when the rider continues. `nav.cancel` and a
  new `nav.goto` forget the kept destination (link-protocol.md 3.10).
- Decision 261230-134000-128's "followed without a preview after a restart" now needs the
  rider's yes; the rest of that record stands.
- New guide event `offer` for the UI; the link sends nothing for it.
