# SPDX-License-Identifier: GPL-3.0-or-later
"""The link protocol's TCP server on the MicroPython unix port, over a storage root.

    build/mpunix/micropython tools/c706sync_mpserve.py ROOT [PORT] [MAX_S]

ROOT holds c706/rides/*.fit (and c706/routes, filled by route.put) as on the
C706's eMMC. Uses the development key
(docs/design/link-protocol.md, section 5). Prints "serving PORT" once
listening; stops after MAX_S seconds when given. Used by tests and to try
tools/c706sync.py against the firmware's own engine running on MicroPython.
"""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
sys.path.insert(0, _here + "/../src")

import asyncio  # noqa: E402

from c706.link import tcp  # noqa: E402
from c706.link.device import Standalone  # noqa: E402
from c706.link.engine import Engine  # noqa: E402


async def main(root, port, max_s):
    eng = Engine(Standalone(root, "unix"), dev_key=True)
    srv = await tcp.start(lambda: eng, "127.0.0.1", port)
    print("serving", port)
    n = 0
    while max_s is None or n < max_s:
        await asyncio.sleep(1)
        n += 1
    srv.close()


if __name__ == "__main__":
    a = sys.argv[1:]
    asyncio.run(main(a[0], int(a[1]) if len(a) > 1 else 7060, int(a[2]) if len(a) > 2 else None))
