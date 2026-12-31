# The download writes whole sectors on sector boundaries and records its flow

- Status: accepted
- Decided by: agent (download speed session)
- Date: 2026-12-30

## Context

With the window of decision 261230-204800-168 the next limit was the file write. The body of
an HTTPS answer starts wherever the response head ended in the first TLS record, so the
partial file's offset was odd from the first chunk on, and every 8 KB write after it began
inside a sector. Measured on the C706's eMMC (verified on hardware 2026-12-30,
`tools/download_bench.py` with `MODE="emmc"`, 8 KB writes from the internal DMA buffer):
5.6 MB/s (1.4 ms a write) when the file offset is a multiple of 512, 2.2 MB/s (3.6 ms) when
it is a multiple of 4, and 0.64 MB/s (12.4 ms) when it is odd: FatFs then hands the driver
sectors at an address inside the buffer that is not aligned for DMA, and the driver copies
them one by one. In a download that was 3.6 of every 5 seconds.

Nothing on the device said where a slow download lost its time; finding the cause above
took a bench script.

## Decision

- **Whole sectors.** The job fills its 8 KB buffer from the reads and writes it when it is
  full: whole sectors, from the start of the buffer, onto a sector boundary of the file
  (`Job._flush`). A partial file that ends inside a sector (a resume) is brought to the
  boundary by its first write. What the buffer holds at the end of an attempt (a dropout, a
  stall, "Finish later", a ride starting) and at power-off is written before the file is
  closed, so a resume still starts at exactly the last byte received. A cancel deletes the
  file as before.
- **The flow record.** The loop counts, per read, bytes and read sizes and where the time
  went: waiting for the socket, inside the socket's read (TLS included), the file write, the
  hash, the sync. `c706.wifi.client` times the first two apart when `Response.timing` is set
  (on MicroPython by taking the stream's read apart into its wait and its socket call; on
  CPython the two count as waiting). Every 5 s a sample is closed with the signal, the
  channel and the internal RAM free. The event log gets two lines per minute for the first
  ten minutes of a job, two per ten minutes after that, and two at the end of every
  transfer, at most 400 per job:

  ```
  maps: flow 60.0 s: 17400 KB, 290 KB/s (per 5 s: 363 367 172 ...), signal -39 dBm channel 11, RAM 24 KB
  maps: flow reads 1342 (192 to 1500 bytes, 3 to 4500, 1147 larger), 76 incomplete, longest wait 634 ms; ms: wait 18059 socket 6158 write 3374 hash 438 sync 36 other 3574
  ```

  Always on: it costs a few additions per read and two clock reads. No network name and no
  address is in it.
- The download screen's detail line shows the signal (decision 261230-204700-167).

## Why

- 12.4 ms of blocked loop per 8 KB became 1.4 ms: the REPL's download with file and hash
  went from 342 KB/s (window of 32, unaligned) to 506 to 533 KB/s, the app's job from 236
  to 268 to 303 KB/s over its first 30 s.
- One line per 5 s would be cut by the event log's own rule (three lines of a shape per
  minute), and a 20 hour download would fill both log files; the per-5-s speeds are kept as
  a list inside the minute's line instead.

## Consequences

- At a power loss the partial file is behind by up to 1 MB as before (the sync interval),
  plus what the buffer held (under 8 KB).
- A resume from an odd offset costs one small write and one copy of the buffer's rest; the
  writes after it start on sector boundaries but no longer on 8 KB boundaries (3.9 MB/s
  measured for such writes, still far above the network).
- `Job.flow`, `Job.signal`, `Response.timing` and `RegionDownload.timing` are new;
  `tests/test_download_speed.py` covers them on CPython and under the MicroPython unix port.
