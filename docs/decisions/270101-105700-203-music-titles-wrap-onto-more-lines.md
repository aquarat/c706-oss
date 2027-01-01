# Music page titles wrap onto up to four lines

- Status: accepted
- Decided by: agent (integration session, owner's request)
- Date: 2027-01-01

## Context

The music page showed the title on at most two lines (one with the HR and power bars on) and
shortened the rest with an ellipsis. The owner asked for longer titles to wrap so more of them
shows. The controls and the volume row keep fixed positions for touch, so the title has the
space between the caption and the progress bar, shared with the artist and the album.

## Decision

`MusicPage.title_layout` picks, in order:

1. The largest font of a new "song" ladder (38, 32, 28, 24, 21 px bold: the "big" ladder with
   21 px added), down to 24 px, in which the whole title wraps into the lines that fit above the
   artist and the album: two lines of 38 px on the full page, down to three of 24 px.
2. Otherwise the same without the album line, now down to 21 px, whose space gives up to four
   lines (four of 21 px on the full page, three of 21 px with the HR and power bars on). The
   album goes before the title drops to 21 px.
3. Otherwise the smallest font in the lines that fit without the album, the last line
   shortened with an ellipsis.

At most four lines. Lines are spaced by the font's height (2 px closer than before). The album
line ends at least 4 px above the progress bar, the strip `draw_progress` clears every second.
The result is kept for the last title, so a play / pause or volume change does not wrap it again.

21 px is the floor because it is what gives a third line with the bars on (90 px of room, three
lines of 30 px; seen on the owner's C706, which has both bars on, 2027-01-01) and it is the
body_bold ladder's second-smallest step, used for values read while riding.

## Why

The album is the least needed of the three lines and the first to give way; the title and the
artist say what is playing. Titles can be up to 184 bytes from iOS (docs/design/media.md), so
a cap and an ellipsis are still needed.

## Consequences

With the bars on, a title that needs two lines now drops the album there too. Goldens
`music_playing.png` (2 px), `bars_music.png` and the new `music_long_title.png` updated; test
`test_music_title_lines` in `tests/test_ui_golden.py`. The track popup is unchanged.
