# SPDX-License-Identifier: GPL-3.0-or-later
"""Civil date <-> Unix seconds, independent of the port's time epoch.

days_from_civil / civil_from_days are Howard Hinnant's algorithms (public
domain), as used by c606-oss main/utc.c.
"""


def days_from_civil(y, m, d):
    """Days since 1970-01-01 for a proleptic Gregorian date."""
    if m <= 2:
        y -= 1
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    mp = m - 3 if m > 2 else m + 9
    doy = (153 * mp + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def civil_from_days(z):
    """(year, month, day) for days since 1970-01-01."""
    z += 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    m = mp + 3 if mp < 10 else mp - 9
    if m <= 2:
        y += 1
    return y, m, d


def unix_from_civil(year, mon, day, hh, mm, ss):
    if year < 100:
        year += 2000
    return days_from_civil(year, mon, day) * 86400 + hh * 3600 + mm * 60 + ss


def civil_from_unix(t):
    """(year, month, day, hour, minute, second) for integer Unix seconds."""
    t = int(t)
    days = t // 86400
    rem = t - days * 86400
    y, m, d = civil_from_days(days)
    return y, m, d, rem // 3600, (rem // 60) % 60, rem % 60
