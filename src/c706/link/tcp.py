# SPDX-License-Identifier: GPL-3.0-or-later
"""TCP transport of the link protocol (docs/design/link-protocol.md, 1.2).

Records `chan:u8 | len:u16 LE | frame` over one TCP connection; sessions
must authenticate (auth.challenge / auth.prove) before anything but `info`.

    srv = await start(engine_fn, host, port)    asyncio server (CPython and
                                                MicroPython); engine_fn() ->
                                                the Engine to use, or None to
                                                refuse the connection
    srv.close()

Used by the simulator (sim/run.py --link-port), by the MicroPython unix port
(tools/c706sync_mpserve.py) and later over Wi-Fi.
"""

import asyncio

from c706.link import frames as F


class TcpTransport:
    kind = "tcp"
    secure = False
    bonded = False

    def __init__(self, writer, max_frame=F.TCP_MAX_FRAME):
        self.w = writer
        self.max_frame = max_frame
        self.lock = asyncio.Lock()
        self.records = 0
        self.bytes = 0

    async def send(self, chan, data):
        rec = F.record(chan, data)        # copies `data`
        await self.lock.acquire()
        try:
            self.w.write(rec)
            await self.w.drain()
        finally:
            self.lock.release()
        self.records += 1
        self.bytes += len(rec)
        return True


async def serve_conn(reader, writer, engine, idle_s=F.TCP_IDLE_S):
    if engine is None:
        await _close(writer)
        return
    t = TcpTransport(writer)
    s = engine.session(t)
    p = F.RecordParser()
    try:
        while True:
            data = await asyncio.wait_for(reader.read(4096), idle_s)
            if not data:
                break
            for chan, frame in p.feed(data):
                await s.handle(chan, frame)
    except (ValueError, OSError, asyncio.TimeoutError):
        pass
    finally:
        s.close()
        await _close(writer)


async def _close(writer):
    try:
        writer.close()
        await writer.wait_closed()
    except (OSError, AttributeError):
        pass


async def start(engine_fn, host="127.0.0.1", port=F.TCP_PORT):
    def conn(reader, writer):
        try:
            eng = engine_fn()
        except Exception:      # noqa: BLE001 - no app yet: refuse the connection
            eng = None
        return serve_conn(reader, writer, eng)
    return await asyncio.start_server(conn, host, port)
