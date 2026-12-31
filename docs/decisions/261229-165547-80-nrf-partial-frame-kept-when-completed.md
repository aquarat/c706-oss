# nRF parser: a partial frame older than 250 ms is kept when the next bytes complete it

- Status: accepted
- Decided by: agent (sensor-log session, review of the frame path for lost pages)
- Date: 2026-12-29

## Context

`FrameParser.feed(data, now_ms)` copied the N74's 250 ms frame assembly timeout
([261228-213904-41](261228-213904-41-nrf-link-phases-for-stock-n74-1156.md)): a partial frame
older than 250 ms was dropped before new bytes were added. On the nRF the time is when the
bytes arrived. Here `now_ms` is when `NrfLink.reader` got them, and the bytes wait in the
8 KB UART ring while the event loop is busy (a map redraw, a collection, a storage write).
When a read ended inside a frame and the next read came more than 250 ms later, the second
half of a good frame was already in the ring, but the first half was thrown away, and the
frame (an ANT+ page, a key press, a status) was lost.

## Decision

On a late read the partial frame is dropped (`expired`) only when the buffered bytes plus the
new ones hold the whole candidate and it is not a valid frame (header or CRC). When they make
a valid frame, or are still too short to tell, it stays (`late` counts these); the CRC check and
the one-byte resync deal with a truncated head once enough bytes are there, so frames behind
it are not lost.

## Why

The timeout's purpose, not letting a stale head swallow the next frame, is kept: a stale head
followed by a new frame still fails the check and goes. The parser cannot know when the bytes
crossed the wire, so the reader's clock must not decide that a frame is broken. The rare path
(only after a stall) builds one small byte string; the normal path is unchanged.

## Consequences

`FrameParser.late`; `tests/test_nrf_golden.py` (`test_frame_split_around_a_reader_stall_is_kept`,
and the timeout test now feeds a stale head followed by a whole frame). docs/design/devices.md
updated.
