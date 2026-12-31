# Simulator front end: stdlib asyncio server, RGB565 dirty rectangles over a WebSocket

- Status: accepted
- Decided by: agent (simulator builder)
- Date: 2026-12-27

## Context

The browser view must show the 320x480 RGB565 screen with low latency at 1x/2x, take mouse
touch, keys and tape controls, and add no dependencies. The rowing-computer simulator used
aiohttp and pushed base64 PNG frames in JSON; its survey recommends binary frames or dirty
rects instead.

## Decision

`sim/server.py` is a small HTTP + WebSocket (RFC 6455) server on `asyncio.start_server`,
standard library only. The display HAL copies each flushed rectangle (rounded out to 4 px
as on the C706) into a panel memory; the server sends changed rectangles from it as binary
messages (10-byte header, raw RGB565 little-endian, zlib-deflated above 2 KB), merged per
client and capped at 30 updates/s. The page converts them with a 64K-entry lookup table and
inflates with the browser's `DecompressionStream("deflate")`. Control messages are JSON.

## Why

No packages to install; the screen arrives exactly as the panel holds it (so screenshots
and the browser agree); deflated RGB565 rectangles are small and cost little CPU on both
sides; merging per client means a slow browser gets fewer, larger updates instead of a
backlog.

## Consequences

Needs a browser with `DecompressionStream` (current Chrome, Firefox, Safari). The server
is meant for localhost (binds 127.0.0.1 by default, no authentication).
