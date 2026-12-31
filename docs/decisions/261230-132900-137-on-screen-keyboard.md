# On-screen keyboard: QWERTY with a digit row, typed on release, hardware keys as a fallback

- Status: accepted
- Decided by: owner ("a simple keyboard implementation, which would be needed later for say,
  postcode based routing"); agent (map installer session) for the design
- Date: 2026-12-30

## Context

A Wi-Fi password needs every printable ASCII character; the next use is a postcode. The
screen is 320 x 480 px and the touch tracker reports a tap only when the finger lifts.

## Decision

`c706.ui.keyboard.TextEntry`, one reusable screen: title, the text with a caret, a hint line
with the character count, five rows of keys.

- **Layout:** ten keys across at 32 px pitch (30 x 59 px keys: about 4.6 x 9 mm if the
  panel is 3.5 inches, which is assumed, not measured), in the QWERTY arrangement, with a **row of digits above the letters** on both letter pages. Three
  pages: lower case, upper case (the shift key switches and stays), symbols (all 32 ASCII
  symbols; "#+=" / "abc" switches). Space, delete and Done on every page.
- **Touch:** a key is typed when the finger lifts, on the key under it at that moment. While
  the finger is down the key under it is highlighted and its character shows at the caret, so
  a finger that landed on the neighbour slides over before it lifts. A touch between keys goes
  to the nearest key of that row. Holding delete deletes on; a slow press types once.
- A stroke across the keys is never a "back" swipe: a swipe right cancels only while the text
  is empty. The title arrow and key A cancel.
- **Hardware keys:** D / E move the highlighted key forward and back (held: a row down / up),
  C types it, A cancels, B closes all menus. The first press only shows the highlight.
- **Options:** masked input (dots, the last character for 1.5 s, a Show key), minimum and
  maximum length, a validator whose message replaces the hint when Done is refused, start on
  the upper case page (postcodes).

## Why

- QWERTY is where people's fingers go; an alphabetical grid has larger keys (seven across,
  45 px) but every letter has to be looked for, and a typical password would need more page
  changes. The digit row removes most page changes for passwords and all of them for a
  postcode.
- Ten keys across is the pitch phones had on 3.5-inch screens. What made it workable there is
  typing on release with a preview, which is what this does; the tall keys and the
  nearest-key rule take the rest of the misses. The text is shown, so a miss is seen.
- The key highlight costs frames at the touch poll rate while the screen is up, which is fine
  for a screen used standing still.

## Consequences

- No key repeat except delete, no cursor movement inside the text, ASCII only. Enough for
  passwords and postcodes; a search field with accents would need more.
- Untested on the C706's touch panel: whether 30 px keys are comfortable is the owner's check.
  The fallback if they are not is a seven-column alphabetical layout in the same screen
  (`keyboard.PAGES` and `build()` hold the layout).
