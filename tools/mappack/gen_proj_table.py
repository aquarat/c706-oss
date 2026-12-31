# SPDX-License-Identifier: GPL-3.0-or-later
"""Print the integer Mercator table used by src/c706/maps/proj.py.

_YT[i] = round(2**29 * (0.5 - ln(tan(pi/4 + lat/2)) / (2*pi))) for
lat = i - 85 degrees, i = 0..170 (world y at zoom 21, 256 px tiles).
"""

import math


def main():
    vals = []
    for i in range(171):
        lat = math.radians(i - 85)
        y = 0.5 - math.log(math.tan(math.pi / 4 + lat / 2)) / (2 * math.pi)
        vals.append(int(round(y * (1 << 29))))
    line = "_YT = ("
    out = []
    for v in vals:
        s = "%d, " % v
        if len(line) + len(s) > 96:
            out.append(line.rstrip())
            line = "       "
        line += s
    out.append(line.rstrip().rstrip(",") + ")")
    print("\n".join(out))


if __name__ == "__main__":
    main()
