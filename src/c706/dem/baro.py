# SPDX-License-Identifier: GPL-3.0-or-later
"""Barometric altitude calibration from the DEM at the start of a ride.

The nRF link turns pressure into baro_alt against a reference sea-level
pressure (NrfLink.qnh_pa, standard 101325 Pa), so the altitude is off by
however far the weather is from the standard atmosphere (8 m per hPa). With
a good GNSS fix and a DEM pack covering the position, the reference is set
so that the barometric altitude equals the DEM's terrain height there:

    qnh = p / (1 - h / 44330) ** (1 / 0.1903)

Conditions: 3D fix, HDOP <= MAX_HDOP, at least MIN_SATS satellites, an
accuracy estimate <= MAX_ACC_M when there is one, and the ride stopped or
started less than WINDOW_S ago (so no ascent is distorted); the median of
SAMPLES one-second estimates is applied once per power-on. The ride's
altitude filter is re-initialised (Ride.altitude_reset()) so the step is not
counted as ascent. Terrain heights in towns and woods can be a few metres high (the
Copernicus DEM is a surface model), which the median over a moving start
does not remove: expect +-5 m (docs/design/dem.md).
"""

SAMPLES = 10
MAX_HDOP = 2.0
MIN_SATS = 6
MAX_ACC_M = 10.0
WINDOW_S = 120
QNH_MIN = 87000.0
QNH_MAX = 108500.0


def qnh_for(pa, h):
    """Sea-level reference pressure (Pa) that makes pressure pa read h metres."""
    k = 1.0 - h / 44330.0
    if k <= 0.0:
        return None
    return pa / (k ** (1.0 / 0.1903))


class BaroCal:
    def __init__(self):
        self.done = False
        self.vals = []
        self.qnh = None
        self.step_m = None       # change of the barometric altitude when applied

    def tick(self, app, dem, lat_e7, lon_e7):
        """Once a second. Returns True when the calibration was applied now."""
        if self.done or dem is None or not len(dem) or lat_e7 is None:
            return False
        tel = app.tel
        ride = app.ride
        st = ride.state
        if st != "stopped":
            t = ride.get("elapsed")
            if t is None or t > WINDOW_S:
                self.vals = []
                return False
        link = getattr(app, "devices", None)
        pa = getattr(link, "pressure_pa", None)
        if not pa or not hasattr(link, "qnh_pa"):
            return False
        ft = tel.get("fix_type")
        hd = tel.get("hdop")
        sats = tel.get("sats")
        acc = tel.get("gnss_acc")
        if ft is None or ft < 3 or hd is None or hd > MAX_HDOP or sats is None or sats < MIN_SATS:
            return False
        if acc is not None and acc > MAX_ACC_M:
            return False
        h = dem.elevation(lat_e7, lon_e7)
        if h is None:
            return False
        q = qnh_for(pa, h)
        if q is None or not QNH_MIN < q < QNH_MAX:
            return False
        self.vals.append(q)
        if len(self.vals) < SAMPLES:
            return False
        v = sorted(self.vals)
        q = v[len(v) // 2]
        self.apply(app, link, q)
        return True

    def apply(self, app, link, q):
        from c706.devices.nrf import baro_altitude
        pa = link.pressure_pa
        old = baro_altitude(pa, link.qnh_pa)
        link.qnh_pa = q
        new = baro_altitude(pa, q)
        self.qnh = q
        self.step_m = (new - old) if (new is not None and old is not None) else None
        self.done = True
        self.vals = []
        if new is not None:
            app.tel.put("baro_alt", new)
        ride = app.ride
        if hasattr(ride, "altitude_reset"):
            # the altitude filters start again from the calibrated value, so
            # the step is not counted as ascent or descent
            ride.altitude_reset()
