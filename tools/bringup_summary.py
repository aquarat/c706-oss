# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-test report -> verdicts on the facts in docs/hardware/c706.md.

Each check names the row of the c706.md summary table (or the open question)
it tests, the claim and its evidence tag there, and a function of the
report's facts that returns (verdict, detail):

    confirmed      the unit behaves as the table says
    contradicted   it does not (fix c706.md and the code)
    not tested     the step did not run, failed before the check, or the
                   owner did not answer
    found          an open question now has an answer (record it)
"""

C = "confirmed"
X = "contradicted"
N = "not tested"
F = "found"

MB = 1024 * 1024


def _f(facts, k):
    return facts.get(k)


def _flash(f):
    v = _f(f, "flash_size")
    if v is None:
        return N, "flash size not read"
    return (C if v == 32 * MB else X), "%d MB" % (v // MB)


def _psram(f):
    v = _f(f, "psram_bytes_est")
    if not v:
        return N, "no PSRAM figure"
    return (C if v >= 6 * MB else X), "about %.1f MB usable" % (v / MB)


def _partitions(f):
    parts = _f(f, "partitions")
    if not parts:
        return N, "partition list not read"
    want = {"nvs": 0x9000, "otadata": 0xD000, "phy_init": 0xF000, "coredump": 0x10000,
            "ota_0": 0x20000, "ota_1": 0xED0000}
    got = dict((p[0], p[3]) for p in parts)
    bad = [k for k, off in want.items() if got.get(k) != off]
    if bad:
        return X, "differs: %s" % ", ".join("%s at %s" % (k, hex(got[k]) if k in got else "missing")
                                           for k in bad)
    return C, "all six at the vendor offsets"


def _yes(key, what):
    def check(f):
        v = _f(f, key)
        if v is None:
            return N, "no answer"
        return (C if v else X), what + (" seen" if v else " not as described")
    return check


def _lcd(f):
    parts = [_f(f, "lcd_colours_ok"), _f(f, "lcd_gradient_ok"), _f(f, "lcd_text_ok")]
    if False in parts:
        return X, "colours / gradient / text: %s" % parts
    if None in parts:
        return N, "not all patterns confirmed"
    ms = _f(f, "lcd_flush_full_ms")
    return C, "colours, byte order and text right; full flush %s ms" % ms


def _touch(f):
    devs = _f(f, "i2c0_devices")
    ok = _f(f, "touch_ok")
    if devs is not None and "0x3B" not in devs:
        return X, "nothing at 0x3B on I2C0 (%s)" % devs
    if ok is None:
        return N, "touch targets not confirmed"
    rng = _f(f, "touch_range")
    return (C if ok else X), "targets %s, range %s, fw %s" % ("hit" if ok else "missed", rng,
                                                              _f(f, "touch_fw"))


def _touch_sum(f):
    c = _f(f, "touch_checksum_counts")
    if not c or not (c.get("sum") or c.get("sum+2") or c.get("other")):
        return N, "no touch records"
    if c.get("sum") and not c.get("sum+2") and not c.get("other"):
        return C, "sum of bytes 0..13 holds for %d records" % c["sum"]
    return X, "checksum counts %s" % c


def _keys(f):
    k = _f(f, "keys_clicked")
    if k is None:
        return N, "keys not pressed"
    rep = _f(f, "key_repeat_ms")
    if len(k) == 5:
        return C, "five keys A..E; hold repeat %s ms" % rep
    return X, "keys seen: %s" % ",".join(k)


def _nrf(f):
    if _f(f, "nrf_alive") is None:
        return N, "nRF step did not run"
    if not _f(f, "nrf_alive"):
        return X, "no answer to the power-on command at 115200 8N1"
    bad = _f(f, "nrf_bad_crc") or 0
    n = _f(f, "nrf_frames") or 0
    return (C if bad * 100 <= n else X), "%d frames, %d CRC errors, reason %s" % (
        n, bad, _f(f, "nrf_power_on_reason"))


def _battery(f):
    mv = _f(f, "battery_mv")
    if mv is None:
        return N, "no battery frame"
    per = _f(f, "battery_period_ms")
    # N74 1.156 reports once a second in full mode (companion spec section 6);
    # c606-oss saw 300 ms on the C606
    ok = 3000 <= mv <= 4500 and (per is None or 200 <= per <= 1200)
    return (C if ok else X), "%s mV, %s %%, every %s ms" % (mv, _f(f, "battery_pct"), per)


def _rtc(f):
    t = _f(f, "rtc_utc")
    if t is None:
        return N, "no valid RTC frame"
    off = _f(f, "rtc_offset_s")
    if off is None:
        return C, "RTC frames decode to a valid UTC date (no host time to compare)"
    return C, "RTC frames decode; %+d s from the host clock" % off


def _imu(f):
    s = _f(f, "sensor_stream")
    if s is None:
        return N, "nRF step did not run"
    if not s:
        return N, "no stream (hold the power key at power-on and run again)"
    g = _f(f, "accel_norm_g")
    hz = _f(f, "sensor_stream_hz")
    if g is not None and not 0.8 <= g <= 1.25:
        return X, "stream at %s Hz but accel reads %.2f g at rest (scale differs)" % (hz, g)
    return C, "%s Hz, accel %.2f g, %s Pa, %s degC" % (hz, g or 0, _f(f, "pressure_pa"),
                                                       _f(f, "baro_temp_c"))


def _gnss(f):
    b = _f(f, "gnss_baud")
    if b is None:
        return (N if _f(f, "gnss_first_nmea_ms") is None else X), "no NMEA"
    first = _f(f, "gnss_first_nmea_ms")
    fix = _f(f, "gnss_fix_ms")
    v = C if b == 115200 else X
    return v, "%d baud, first NMEA after %s ms, fix %s, types %s" % (
        b, first, ("after %s ms, %s sats" % (fix, _f(f, "gnss_sats"))) if fix else "none",
        ",".join(_f(f, "gnss_types") or []))


def _emmc(f):
    m = _f(f, "emmc_mounted")
    if m is None:
        return N, "storage step did not run"
    if not m:
        return X, "did not mount"
    if _f(f, "host"):
        return N, "host filesystem (simulator run)"
    tot = _f(f, "emmc_total_bytes") or 0
    fr = _f(f, "emmc_freq_mhz")
    ok = 6 * 1024 * MB <= tot <= 9 * 1024 * MB and fr in (40, None)
    return (C if ok else X), "%.1f GB at %s MHz, write %s kB/s, read %s kB/s, 8 KB read %s ms, vendor dirs %s" % (
        tot / 1e9, fr, _f(f, "emmc_write_kBps"), _f(f, "emmc_read_kBps"),
        _f(f, "emmc_rand8k_ms"), _f(f, "vendor_tree"))


def _usb(f):
    if _f(f, "host") or not f:
        return N, "not run on the device"
    return C, "the self-test ran over the USB-Serial-JTAG REPL"


def _audio(f):
    v = _f(f, "es8311_on_i2c0")
    if v is None:
        return N, "audio step did not run on the device"
    if v:
        t = _f(f, "audio_tone")
        if t is None:
            return C, "ES8311 answers at 0x18 on I2C0 (id %s); no test tone played" % _f(f, "es8311_id")
        return C, ("ES8311 answers at 0x18 on I2C0 (id %s); test tone %s (on the vendor pins: "
                   "check that it was heard)" % (_f(f, "es8311_id"), "played" if t else "cut short"))
    return F, "no ES8311 at 0x18 on I2C0: it is on another bus"


def _nrf_fw(f):
    v = _f(f, "nrf_fw")
    if v is None:
        return N, "no version frame"
    return F, "nRF firmware %s (c606-oss saw 0.42.11)" % v


def _charging(f):
    a = _f(f, "status_f0_usb")
    b = _f(f, "status_f0_battery")
    c = _f(f, "status_f0_charging")
    if a is None and b is None and c is None:
        return N, "F0 not compared with and without USB"
    return F, "F0 with USB %s, charging %s, on battery %s" % (a, c, b)


def _ant(f):
    ok = _f(f, "ant_scan_ok")
    if ok is None:
        return N, "ANT step did not run"
    found = _f(f, "ant_found") or {}
    pages = _f(f, "ant_pages") or {}
    seen = ", ".join("%s %d" % (k, v) for k, v in found.items() if v)
    return (C if ok else X), "scan %s; found %s; pages %s" % (
        "ended" if ok else "never ended", seen or "nothing", pages)


def _ble(f):
    if _f(f, "ble_ok") is None:
        return N, "BLE step did not run"
    return C, "NimBLE scan saw %s devices" % _f(f, "ble_devices")


def _backlight(f):
    return _yes("backlight_ok", "five levels")(f)


# (id, c706.md row, claim, evidence tag in c706.md, check)
ASSUMPTIONS = (
    ("soc-flash", "SoC", "32 MB flash DIO 80 MHz", "c606-oss hw", _flash),
    ("soc-psram", "SoC", "8 MB octal PSRAM", "c606-oss hw", _psram),
    ("partitions", "Vendor partitions", "nvs/otadata/phy_init/coredump/ota_0/ota_1 at the vendor offsets",
     "c606-oss hw", _partitions),
    ("display", "Display", "320x480 RGB565 over i80 8-bit, byte swap, INVOFF, self-initialising", "c606-oss hw", _lcd),
    ("display-4px", "Display", "CASET/RASET windows 4 px aligned", "c606-oss hw",
     _yes("lcd_grid_ok", "grid and 1 px frame")),
    ("backlight", "Backlight", "LEDC 10-bit 20 kHz on GPIO10", "c606-oss hw", _backlight),
    ("touch", "Touch", "AXS15231 at I2C 0x3B on SDA 21 / SCL 12, 1:1 coordinates", "c606-oss hw", _touch),
    ("touch-checksum", "Touch", "record checksum = sum of bytes 0..13", "c606-oss re, untested", _touch_sum),
    ("keys", "Keys", "five keys A..E via nRF 0x49 frames, click / long (repeat ~250 ms) / release",
     "c606-oss hw", _keys),
    ("nrf-link", "nRF coprocessor", "UART2 42/41 115200 8N1, CRC-16/XMODEM frames, power-on handshake",
     "c606-oss hw", _nrf),
    ("battery", "Battery", "00/52 every second (N74 1.156): filtered mV and percent",
     "companion spec section 6, unverified", _battery),
    ("rtc", "RTC", "'S' frames: UTC date and time", "c606-oss hw", _rtc),
    ("imu", "IMU / baro", "F1 subtypes 00/01/03/04/0A in full mode (10-50 Hz); no gyro; "
     "accel scale uncalibrated", "companion spec section 7, unverified", _imu),
    ("gnss", "GNSS", "Airoha on UART0 1/0 at 115200, NMEA, first NMEA within ~1 min", "c606-oss hw", _gnss),
    ("emmc", "eMMC", "8 GB on SDMMC slot 1, 4-bit, 40 MHz, vendor FAT tree", "c606-oss hw", _emmc),
    ("usb", "USB", "USB-Serial-JTAG console works while running", "c606-oss hw", _usb),
    ("audio", "Audio", "ES8311 codec at I2C 0x18", "c606-oss re", _audio),
    ("ant", "nRF coprocessor", "ANT+ scan and channels through the nRF after the 8 s hold-off",
     "c606-oss hw", _ant),
    ("ble", "Wi-Fi / BLE", "ESP32-S3 radio (NimBLE central)", "ours, untested", _ble),
    ("q-nrf-fw", "Open questions", "nRF firmware version on our unit", "open", _nrf_fw),
    ("q-charging", "Open questions", "charging state reporting (F0 byte)", "open", _charging),
)


def summarize(report):
    facts = report.get("facts") or {}
    rows = []
    for ident, row, claim, tag, fn in ASSUMPTIONS:
        try:
            verdict, detail = fn(facts)
        except Exception as e:     # a malformed fact must not hide the other rows
            verdict, detail = N, "check failed: %r" % (e,)
        rows.append({"id": ident, "row": row, "claim": claim, "evidence": tag,
                     "verdict": verdict, "detail": detail})
    return rows


def format_summary(report, rows=None):
    rows = rows if rows is not None else summarize(report)
    out = []
    steps = report.get("steps") or []
    out.append("Self-test %s, firmware %s, board %s" % (report.get("stamp"), report.get("fw"),
                                                         report.get("board")))
    out.append("Steps: " + ", ".join("%s %s" % (s["name"], s["status"]) for s in steps))
    if report.get("board") == "sim":
        out.append("Simulator run: the verdicts show the tool chain works against the emulators; "
                   "they say nothing about the hardware.")
    if report.get("hung_last_run"):
        out.append("A previous run hung in step %r" % report["hung_last_run"])
    out.append("")
    out.append("Against docs/hardware/c706.md:")
    w = max(len(r["id"]) for r in rows)
    for verdict in (X, F, C, N):
        for r in rows:
            if r["verdict"] == verdict:
                out.append("  %-12s %-*s %s [%s]: %s" % (verdict, w, r["id"], r["claim"], r["evidence"],
                                                         r["detail"]))
    counts = {}
    for r in rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    out.append("")
    out.append("Totals: " + ", ".join("%s %d" % (k, counts[k]) for k in (C, X, F, N) if k in counts))
    bad = [s for s in steps if s["status"] in ("fail", "error", "timeout")]
    for s in bad:
        out.append("  step %s %s: %s" % (s["name"], s["status"], "; ".join(s.get("notes") or [])))
    return "\n".join(out)
