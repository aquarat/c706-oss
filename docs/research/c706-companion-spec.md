# Magene C706 companion firmware: replacement specification and recovery assessment

28 December 2026 · [Original questions](nrf-own-firmware.md#brief-for-the-outsourced-reverse-engineering-agent) · [Hardware notes](../hardware/c706.md)

**Assessment: NO-GO for installing a custom nRF image with guaranteed closed-case
recovery.** The stock ESP32 has a UART updater. A *running* companion can request
the resident boot path. We have neither the receiving bootloader nor evidence
that a failed application leaves a powered, reachable updater. A verified ESP32
backup alone cannot restore the nRF. Keep the factory companion on the only unit.
There is enough evidence to implement the application on a separate board and
test the ESP client against a much more accurate simulator.

**Target for this unit: N74 1.156.** Both eMMC product records report
this version. The public package has been obtained and its application
executed offline. Apply the [1.156 differences](#n74-1156-differences)
to the original 1.142 analysis, particularly the new sixth power state,
key-driven GPIO writes, larger UART queues and changed ANT closure status.
No staged rescue image was present in either update directory at acquisition
(§11). The identified N73 1.967 sender selects applications (§2). The
[offline replay](handoff156.py) tests the handoff on the public N74 1.156
application and stops at a synthetic vector (§3).

**Is replacement necessary?** No current M1 requirement has been shown
to need it. Start with stock N74 1.156 and adapt the ESP. All ten ANT
profiles in the ESP manager have bidirectional eight-byte paths in the
Nordic application (§8). Live AXS button events, Quarq responses, radar
interpretation and concurrent operation still need verification. The
owner accepts opening this experimental device as a last resort if it
becomes unbootable. That changes the acceptable fallback, not the evidence:
physical access, permitted debug readback and repair remain unproven.

**First ESP fix:** raw `F0=1` means *No Charge* to the stock ESP. The
current open-source host treats it as external power and can suppress
critical shutdown on battery. Raw 0 also covers full. Keep cable detection
and low-voltage protection separate (§6). Actual current remains unmeasured.

**Quick links:** [Images](#1-evidence-acquisition-and-memory-layout) ·
[Updater](#2-stock-updater-and-automatic-recovery-attempts) ·
[Recovery gates](#3-handoff-failure-and-recovery) ·
[UART](#4-runtime-uart-specification) ·
[Power states and pins](#5-boot-power-states-gpio-and-keys) ·
[Charging](#6-power-source-temperature-and-fuel-gauge) ·
[Sensors](#7-rtc-retained-records-sensors-and-lighting) ·
[ANT and BLE](#8-radio-subsystem) ·
[Implementation handoff](#9-reimplementation-and-validation) ·
[Backup](#10-verified-esp-backup-procedure-and-limitations) ·
[eMMC](#11-emmc-access-and-ram-reader-feasibility)

| Question | C706 finding | Confidence |
|---|---|---|
| Which images? | Product **50**, manufacturer **107**, nodes **73 ESP32-S3** and **74 nRF52832**. N73 1.967 matches the active application by SHA-256. N74 1.142 and 1.156 start at `0x30000`. | High for ESP and cached N74 1.156 identity. No Nordic readback, silicon marking, stack FWID or loader revision. §1 |
| How does stock update? | Custom `A5` UART, command `01`, pages `24/25/26`, 128 decoded bytes per full packet. CRC, file checks and stop-and-wait responses on the sender. | High for N73 and N74 application handoff; loader acceptance unobserved. §2 |
| Can it recover? | Software handoff via retained RAM, GPREGRET and the resident reset vectors. No established independent entry, rollback, BLE DFU or power hold. | High for the handoff, unknown after the jump. §3 |
| Will stock overwrite a replacement? | A latched loader-mode report can trigger a search on eMMC. Silence since ESP startup does not take that branch. No demonstrated unconditional overwrite on version mismatch. | High for the branches, unknown for a hypothetical custom version. §2 |
| What must a replacement do? | Supervise power, charge and temperature; run five keys, reset/rail sequencing, six-position lighting, clock, sensor bus, ANT and a configuration-dependent BLE service; preserve UART and reset behaviour. | High for the dispatch, data structures and code paths. Electrical roles, timing and production configuration need measurement. §§4–9 |

## 1. Evidence, acquisition and memory layout

### What was actually verified

- **Device, verified on hardware 2026-12-28:** ESP32-S3 rev 0.2, 8 MiB PSRAM,
  32 MiB SPI flash, Secure Boot and Flash Encryption reported disabled. Two
  full reads agreed. Partition table MD5, ESP bootloader and application
  checksums and appended SHA-256, manifest and split files verified. OTA0 was
  selected; OTA1 was erased. The active app starts at flash `0x20000`, is
  11,061,520 bytes including its digest, and was built 17 March 2026. Its hash
  is the N73 1.967 **payload** hash below. No persistent writes, erases, upgrades
  or eFuse changes were requested. USB returned after reset. No restore was tried.
- **Coverage:** the private backup includes the ESP bootloader, partition table,
  NVS, OTA data, PHY, coredump, both slots and gaps. eMMC did not mount during
  this operation. Neither eMMC nor the nRF's internal flash is in the backup.
  A separate selective eMMC read (§11) recovered the cached version.
  No live companion UART trace or direct Nordic flash readback was obtained.
  A repeat offline search of the verified **entire** SPI image on the Mac
  found no matching first 32 bytes of either N74 package or decoded image,
  plausible 16-word Nordic vector table (§3), or cached version pair
  for either release (§2). The coredump partition was erased. Only match counts were
  collected. This does not exclude differently encoded data.
- **Image evidence:** unless qualified, `N73` addresses below refer to public
  1.967 and `N74` to public 1.142. Observations are static except for
  explicitly identified hardware and offline execution tests.
  Names are descriptive except where taken from logs.
  Inferred net names, units and meanings are marked as such. `+` denotes a
  decoded payload offset. N73 maps `+0x20 → 0x3c3a0020` and
  `+0x6d0020 → 0x42000020` in their respective segments. N74 addresses are
  Cortex-M Thumb virtual addresses; subtract `0x30000` for file offsets and
  clear the low bit of code pointers. Tools: Espressif Xtensa binutils
  14.2.0_20241119, Capstone 5.0.9 M-class. Values in wire layouts are hex;
  ordinary pin, size, time and channel numbers are decimal.
- **H** = [HighwayStar/c606-oss hardware notes, ec9f1ee](https://github.com/HighwayStar/c606-oss/blob/ec9f1ee/docs/HARDWARE.md#L452).
  The C706 section starts at line 452; much of the earlier text is C606.
  H's C706 test used a different unit/build. **P** =
  [patrikduksin/cycling research and unpack.py, 07e15a2](https://github.com/patrikduksin/cycling/tree/07e15a2dbf970379e2ac82341f5e9af9fc5f50e1/devices/c606/research).
  **R** = this project's client, simulator and policy. They provide compatibility
  targets, not independent measurements. Proposed tests and implementation
  choices below are recommendations. Unknowns stay unknown across board revisions.

### Obtaining and identifying the packages

The [official Android download](https://www.onelap.com/jumper.php?package=OnelapFit&client=Android)
served OnelapFit v1.8.2, 96,539,351 bytes, SHA-256
`b353da4d918771f579dbec42b8eceb4d96f03b63291a4002823656a3ce19577f`.
Static APK/DEX inspection with JADX 1.5.3 (44 decompilation errors overall):
`ConstBleDeviceModel` and `WifiFileDown.00342341.js`'s product list identify the
C706 as SPU 50. `BleRequestService.nodeFirmware` and `ReqSRAPNodeVersionBean`
give this read-only catalogue request for a **known** node/version:

```text
POST https://rfs-fitness.rfsvr.net/api/app/v1/node/version
Content-Type: application/json

{"node_manufacture_id":107,"node_id":74,"node_fw_version":"1.156"}
```

Check the JSON `code` as well as HTTP status. Using the ESP version `1.967`
for node 74 returned catalogue 404. Product release, individual node version
and inner build strings can all differ. `srapCheckFirmware` requires additional
product context; `srapOTAInfoSingle` describes a product manifest with `Nodes`,
individual versions, URLs, size, MD5 and method. No serial number or account
was needed for these node lookups. No claim that these are all releases, the
latest versions, or an approved pairing for every region.

| Catalogue package | Bytes | Catalogue MD5 (matched) | CRC trailer | Decoded identification |
|---|---:|---|---|---|
| [N73_V1.729_A.bin](https://firmware.rfsvr.net/uploads/files/2025/05/1971b202bdddac2ca9448d9418b8a462.bin) | 10,347,970 | `14f91f2bcbc23c08e6b95a78f0d637e7` | `2B BE` | `C706_V1.727-dirty` |
| [N73_V1.967_A.bin](https://firmware.rfsvr.net/uploads/files/2026/03/19d05035c7eaeddf63c66d34e6ca6333.bin) | 11,061,650 | `95622d4ea92ed4daa70dc865941ab7a9` | `5D 0E` | `C706_1.9_oversea_V1.967` |
| [N73_V2.110_A.bin](https://firmware.rfsvr.net/uploads/files/2026/09/1a0cdb316e3e85da4f958b346aaa07d2.bin) | 11,608,130 | `d299ca3a4327be092c31306edd79f330` | `97 64` | `C706_2.1_oversea_V2.109-dirty` |
| [N74_V1.142_A.bin](https://firmware.rfsvr.net/uploads/files/2025/08/198824dada00ad9d75d0c704795bf6e1.bin) | 73,886 | `efd576708db22755c3d75b1d1ce7052d` | `63 D3` | `NRF52832_APP`, `HV001`, Aug 4 2025 10:02:40 |
| [N74_V1.156_A.bin](https://firmware.rfsvr.net/uploads/files/2025/10/199dbf3b9eda541cb2400c2414b96af5.bin) | 73,726 | `6a98df8794a27e5ea05f032c00287cd9` | `C3 31` | `NRF52832_APP`, `HV001`, Sep 25 2025 20:22:20 |

SHA-256, downloaded package then decoded application for each:

```text
N73 1.729
a4030a39d131e08cf4c8f0de91c4145624a233162dea6a51c85d23815d1ce281
4c0731f67a41c46bdaeaf607d9732f7f244af9546328d98c93ba22f6be78a933
N73 1.967
8d9d015d2c9ffc82c7c7b0a85dcbbf40c2307f255182d29a5eb531c0554bcf42
908cb8b00f9da09a56998c4b51fb65842960bfccb294e5ed5b30c2842b418944
N73 2.110
666af44fb6e0c38134654fe71e6c86ffc8d5459b923eb6975d30c0dfa9febdf0
6f8a284f4f9e017364d9d97e72ae4f47abeba86e305f4d0a6a1e836837fcaca4
N74 1.142
002e88676d6fb44ddf799853391264fb03dde37dc0e5f46d9287c5866c91c8b8
8157423fc474d6fb281f498fe7f8f138c648762528506f90a62c423bebec9102
N74 1.156
675b9d04f5d304a908eaf95677b813ccb6af69c163a86c566488d012496b7f11
7f42af626ea4877162b3c219e29b5c1673d971cbe3b53d5f1392df56e4364fc7
```

**Offline decoding, all five verified:** P's `unpack.py:decode_package` works
unchanged. Validate `binascii.crc_hqx(raw[:-2],0)` against the final LE16.
The 128-byte header starts `3F C8 10 E8` on disk. XOR with repeating
`9A 92 45 42` to get `A5 5A 55 AA`. For body byte `i` XOR the stored byte at
`128+i` with mask byte `i%4` and decoded header byte `6+i%2`. Exclude the
trailer. The N74 body mask for 1.142 is `DF 9D 00 4D`. Validate size, target, vectors
and hashes independently. These checks identify a file; they give no authority
to install it. Keep all vendor images, personal flash and radio credentials
outside the repository.

### N74 application and RAM

| Offset / address | Observed value | Interpretation |
|---|---|---|
| `+0` | `C8 E5 00 20 81 04 03 00 89 04 03 00 F1 03 03 00` | MSP `0x2000e5c8`, reset `0x30480`, NMI `0x30488`, HardFault `0x303f0`. |
| `+0x400` | Exact 128-byte decoded header copy. Words at header `+08,+0C,+10,+14,+18` = `400,30000,1201C,1201C,80` hex | 73,756-byte image `[0x30000,0x4201c)`. Both size words equal this body length; partition capacity is unknown. |
| `+0x42c`, `+0x44c`, `+0x458`, `+0x468` | `NRF52832_APP`, `FV1.000.00`, `HV001`, build timestamp | Target consistent with 512 KiB flash / 64 KiB RAM nRF52832. `FV1.000.00` is not the catalogue version. |
| `0x30480 → 0x3175c → 0x30200` | Startup, load SP, scatter loader `0x30cd8`, main `0x36f6c` | Application expects initialized RAM and a resident Nordic stack. |
| `0x41c20` | `0x41dc8,0x20007220,0x32e4,0x30d9e` | Compressed initialized data expands to `[0x20007220,0x2000a504)`. |
| `0x41c30` | `0x4201c,0x2000a504,0x40c4,0x32908` | Zero-initialized region through `0x2000e5c8` exclusive. Preserve the separate high-RAM records below. |
| `0x41774`, `0x3e3d0` | `0x20007220` | RAM boundary supplied during stack configuration. This is build-specific; negotiate RAM requirements again when changing the radio stack. |

**How to reproduce the tables.** The power transitions and ANT channel
records are in compressed initializers. Searching the raw file for the callback
addresses misses them. This independent Python fragment reproduces the expansion
at `0x30d9e` (1.142) or `0x30d8e` (1.156). The first consumes the final
596 bytes. The second consumes 609 bytes and leaves three zero pad bytes.
Use only offline on the two hash-checked images above.

```python
def initialized_ram(app):
    start, size, pad = {0x1201c: (0x11dc8, 0x32e4, 0),
                        0x11f7c: (0x11d18, 0x32f4, 3)}[len(app)]
    src = iter(app[start:])
    out = bytearray()
    while len(out) < size:
        tag = next(src)
        literals = (tag & 7) or next(src)
        run = (tag >> 4) or next(src)
        for _ in range(literals - 1):
            out.append(next(src))
        if tag & 8:
            distance = next(src)
            assert 0 < distance <= len(out)
            for _ in range(run + 2):
                out.append(out[-distance])
        else:
            out.extend(bytes(run))
    assert len(out) == size and bytes(src) == bytes(pad)
    return out  # index = RAM address - 0x20007220

def power_transitions(app):
    from struct import iter_unpack
    data = initialized_ram(app)
    start = 0x2000a40c - 0x20007220
    rows = {}
    count = 27 if len(app) == 0x11f7c else 25
    for old, event, new, callback in iter_unpack("<BBBxI", data[start:start+count*8]):
        assert (old, event) not in rows and callback & 1
        rows[old, event] = new, callback - 1
    assert len(rows) == count and rows[5, 3] == (5, 0x388f2 if count == 27 else 0x3888e)
    return rows  # evaluate callback before committing new state
```

### N74 1.156 differences

**Use this profile for the owner's hardware.** The ESP cache matches the
official 1.156 application identity (§2). These are binary comparisons and
offline tests, subject to the cache caveat. Address references elsewhere
remain 1.142 unless marked. Never apply a single relocation to all functions.

| Feature | 1.156 evidence and implementation consequences |
|---|---|
| Image | 73,596 bytes `[0x30000,0x41f7c)`, MSP `0x2000ec30`, reset `0x30480 → 0x31754 → 0x30200`, HardFault `0x303e0`, main `0x36fd0`. Header copy at `+0x400` matches; one plausible aligned vector table, at offset 0. |
| RAM | Scatter entries `0x41b70/80`: initialized `[0x20007220,0x2000a514)`, zeroed `[0x2000a514,0x2000ec30)`, source `0x41d18`, zero routine `0x328fe`. Still reserve the high records. |
| State machine | `0x38b08` initializes 27 rows at `0x2000a40c`, current state `0x2000dea0`. Scheduler `0x33160`, event submit `0x38b34`, action before commit `0x38ae4`. For rows 1–25 of §5 in binary order every callback moved by `+0x64`; one destination changed. Apply the three rows below. |
| UART | `0x3c004` still uses two 128-byte hardware buffers. `0x3c630` initializes **ten** RX slots at `0x2000cef4` (stride 102) and **ten** TX slots at `0x2000d2f0` (stride 202). `0x3c5e8` services one TX and one RX. Frame assembly `0x39a50`, dispatch `0x3ce8c`. Higher queue depth does not increase the frame size. |
| Handshake | Reasons 4/6 at `0x3890e–24`, identity `0x3c950` from `0x41910`. Replace vector 5 in §9 with `A5 0E 6F F1 04 01 01 01 4A 00 6B 00 FF 00 38 0B 76 F7`. Verified in offline execution with both request types. |
| Boot and WDT | Mode handler `0x3cae0`, teardown `0x38994`, argument `0x3c2e4`, timer callback `0x3aa08`, retained handoff `0x3c2fc–370`, application return check `0x394c6`. WDT `0x39b34 → 0x3c07c`, configuration at `0x41828`. Same 10 s setup, RR0, `B1`, `A5A5A5A5`, request byte and vector jump in replay. |

**Corrections to §5 for 1.156** (events in hex):

| From | Event | To | Action | Meaning |
|---|---|---|---|---|
| 5 | `05` | **6** | `389EA` | Replaces immediate `5 → 4`. Power value 3 lowers P0.04, then runs common teardown. |
| 6 | `10` | **4** | `38A7C` | Delayed completion; action just returns success. This is the only listed exit from state 6. |
| 5 | `01` | **5** | `38AD8` | Reassert P0.04 high, P0.27 low, pulse P0.18 high for D(5), then low (`0x3934a`). |

`0x389f4 → 0x38ab4` starts a one-shot `0x4000`-tick timer (~1 s,
RTC config `0x415a4`, init `0x33298`). Its callback `0x38a80` calls a
no-op at `0x38d70` then posts `10`. This timer is also armed on full
shutdown; state 1 ignores `10`. In replay an early `01` in state 6 had
no transition, the timer reached 4, and a subsequent `01` reached 5.
Keep the pending state explicit, with a regression test for key and
power changes during this interval. A missed callback is a distinct
fault: do not silently strand the replacement in state 6.

Key setup `0x38cc8` installs the five records and the GPIO callbacks at
startup; `0x36f90` starts the scan timer on the configured edge.
`0x3c26c` scans every 164 ticks while active and clears remembered keys
after >100 idle scans. `0x38bd0` sends supported key reports and posts
`01` for callbacks other than long A; long A posts `02` outside state 5.
Thus even ordinary clicks in 5 now generate **local pin writes**. Replayed
all five single clicks: each emitted its `49` frame and the `5/01` pin
sequence. P0.27 can be driven low independently of the thermal check.
Do not copy that side effect without a hardware safety review. The B+C
comparison at `0x38b7c` still posted its first `0A` at scan 443 in the
§9 simultaneous-key test; the subsequent A reset used `0x38a48`.
The old key shutdown/rearm functions are stubs (`0x38d84/0x38d70`).
Long A alone sends `02` in state 4; that pair has no transition. Test
release separately from hold.

**1.156 charge and sensor cross-checks.** The three §6 calibration arrays
are byte-identical, including the NTC reversal. Charge check `0x3872c`,
thermistor `0x398b4`, thermal decision `0x387e0–7fc`, 85% policy
`0x38800–81c` and raw F0 `0x38844` retain the §6 semantics. The §9 replay
reproduced the startup threshold, F0 cases and thermal boundaries. `08`
still couples sensor rate and the charge limit (`0x395a2`). RTC tick
`0x399b8`, set `0x3bf80` and serializer `0x3c762` passed the same
minimum-time, year-end and leap-day tests. F1 callbacks for
`00,01,03,04,0A` are `39794,397D8,3981C,395DC,39988`; no `02` found.
**Retained startup colour moved to `0x2000ff60`** (load `0x38e34`,
store `0x38f04`), from `0x2000ffa8`. RTC, handoff, battery and fault
records retain the §7 locations.

**1.156 radio changes.** ANT event `07` now reports **4**, the same as
`08`; see §8 before implementing reconnects. Two BLE manufacturer matching
rules also changed. All 13 initial ANT channel configurations match 1.142.

**Stack attribution:** in 1.142, `0x3e5b0` SVC `10`, `0x3e42e–0x3e4a8` SVC `69`,
`0x3e4b0/0x3e4e0` SVC `60/61`, and `0x3e360` SVC `FA` support both BLE and
ANT. The same calls in 1.156 appear at `0x3e57c`, `0x3e3fa–474`,
`0x3e47c/4ac` and `0x3e32c`. The RAM boundary is still `0x20007220`.
A multiprotocol SoftDevice such as the S332 family is plausible, medium
confidence. No exact family/version or FWID is proved. There is no MBR,
lower SoftDevice region, identified resident loader, UICR dump or demonstrated
settings partition in the N74 file. We cannot say whether a separate release
has ever shipped them. Do not select a linker script from the chip name alone.

**Independent hardware evidence.** [Magene declaration MG2026DA03](https://device.report/m/a747f582d028578f84728712dcb3125b09ad82c58819f09170bc6730df6ed2cf)
links C706 to P0101366. The September 2025 FCC sample, hardware 1.0,
software V1.730, has separate BLE test reports naming
[N52832](https://fccid.co/api/files/s2/fccids/2ALZG-50/files/5d43384a_Test_Report_1.pdf)
and [ESP32-S3](https://fccid.co/api/files/s2/fccids/2ALZG-50/files/b6058f6b_Test_Report_2.pdf)
(§3.2). This supports two BLE-capable radios. The [filing](https://fccid.io/2ALZG-50)
lists internal photographs in 2025 and 2026. Neither board equivalence
nor the power circuit was established. No matching public factory image,
resident loader, schematic or service procedure for independent entry was
found in the public material reviewed.

**C606 comparison only:** the same lookup and decoder worked for N21 1.956
and N22 1.628/1.902. N22 says `NRF52810_APP`, starts at `0x12000`, reads three
keys and configures 12 ANT channels. Its mode response class, radio mapping,
sensor lengths and board logic are unsafe defaults for the C706. N22 is never
a C706 restore candidate. Comparison package SHA-256 values in that order:

```text
eb25564377c5be2af667b07d1d151d61ff2f459459d02ac1f3de39119ba698a5
b69eea5a60109cace1677a6b6f876b3a6ac01cb3a5cf5548e2bea438d78fb65b
52437d4246744a6405aac58de575fa546170b860b541c96c9ab4a50e420f43bb
```

## 2. Stock updater and automatic recovery attempts

**N73 sender, high confidence.** This is a description for offline trace
analysis. No loader session was started. The startup query and updater use
the §4 framing, type `02`, command `01`. `0x421c516b–0x421c5187` constructs the
configuration and supplies UART builder `0x420626c8` to initializer `0x422406a8`.
The bytes `00 02 80 00 49 4A 05 9A` occur at payload offsets `0x7e7b50`,
`0x855fd0`, `0x8eaea0` in the three N73 releases respectively. The first two
halfwords are 512 and 128. `0x422406f8–0x4224070c` copies the **second** to
slave context `+12`. Next are node IDs 73 and 74, retry limit 5, then the
header mask. This pairing led to the successful node lookup.

`p` is the UART payload, starting at frame byte 6. LE16/LE32 are little-endian.

| Phase | Payload and state change | N73 evidence |
|---|---|---|
| Identify mode | `24 01 FF FF 00 FF FF FF`; response `24 01 echoLo echoHi 00 mode FF FF`. Mode 0 loader, 1 app. Silence is ambiguous. | `+0x115dd4`, `0x4206d4fc → 0x420626c8`, `0x42240078–0x4224018b`. N74 app emits **type 04**. |
| Prepare | Check file size >129. `B = size−130`, `K = ceil(B/128)`. Verify outer CRC, find decoded magic, read header and derive body mask. | `0x4223e610,0x4223e665–84`, `0x4223e799–d9,0x4223e840–a2`, `0x4223e933–0x4223ea02`. The 1024-byte CRC I/O buffer is unrelated to packet size. |
| Handoff | Page `24`, operation `00`; serializer uses `24 op echoLo echoHi 00 FF field FF`. Request word `000000FF` hex yields `24 00 FF 00 00 FF 00 FF`. A response with operation 0 and `p[4]=0` advances. | `0x4224049c–c5`, `0x4223eb8e–b3`, `0x4223ffd9–e5`. Who produces the transition reply is unverified. |
| File info | `25 02 00 <B:LE32> <K:LE16> 00 00`. Compare returned `p[1]`, size `p[3:7]`, count `p[7:9]`, then send index zero. | Constants `0x4223e500–06`, request `0x42240037–72`, pack `0x4223ec20–5e`, match `0x4224024c–a1`. |
| Data | `26 <5+n:LE16> <index:LE16> <n decoded body bytes>`. Seek `128+index×128`. Final `n=B−index×128`. Transfer includes the header copy at body `+0x400`, excludes outer header/trailer. | `SendPackettoSL 0x4223ecbc`, `0x4223ed9e–df`, `0x4223eb10–52`, `0x4223ec61–a8`. |
| Data reply | Index in `p[3:5]` must match outstanding packet and `p[5]` must be zero. Increment or move to state 3 after the last accepted index. | Dispatch `0x4223ff00`, `0x422402a9–da`, `0x4224033c`. |
| Completion | Request word `FF0100FF` hex produces `24 01 FF 00 00 FF FF FF`. Unlike startup, `p[3]` is zero. Operation 1, mode 1 and the post-transfer flag lead to state 4. No echo check evident here. Close file. | `0x42240533–62`, `0x42240078–80`, `0x42240128`, `0x4224017c–8d`, `0x4224065a–6f`. |

For N74 1.142 this predicts **577 packets** numbered 0–576, last **28 bytes**.
For N74 1.156 it predicts **575 packets** numbered 0–574, last **124 bytes**.
Full payload 133 bytes → `N=89`, 141 bytes on wire. R's `MAX_FRAME=136`
and `N<85` hex cannot encode/decode such a packet. Use a separate offline
trace decoder. Keep application and loader length limits distinct. N73 packs
type 2, cmd 1 at `0x4223ecb0–b7`; header and CRC at `0x42062710–61`.
No Nordic SLIP/serial DFU encoding appears on this path.

Timeout counters: 3000 handoff/data, 5000 info, 3000 final query with retry
limit 30; elapsed comparison and resend `0x42240588–be`, two possible restarts
after cleanup `0x42240675–a2`. Units likely milliseconds; loader residency
unknown. Catalogue MD5 matched offline. ESP verifies the container CRC and
uses per-frame CRC. N74 running application checks frame CRC. **No receiving
loader checks have been observed**, including inner checksum, signature,
target, downgrade policy, staging, commit order or rollback.

### What happens on stock startup

**Silence since ESP startup does not trigger automatic companion recovery.**
There are two counters. In N73 1.967 the mode byte at `0x3fca82f4` starts
at `FF` (payload `+0x6cd368`). Pages `24–26` go through `0x420631ec →
0x420632e6`. For source 0 and `24 01`, `SendPackDataToStoreQueue`
(`0x421c4f00–23`) stores `p[5]`. Getter `0x421c4ef4` returns that byte.
`ArmStateProcess` state 0 (`0x4206e4b1 → 0x4206e50a`) acts on the **last
value**, with no freshness check evident here:

| Mode | State 0 action in N73 1.967 | Evidence |
|---|---|---|
| `02–FF`, including no reply | Poll immediately and every 20 iterations. Clear the loader counter. When the separate counter at `0x3fcb0974` exceeds 59,999, take the **ESP restart** path. | `0x4206e510–49 → 0x4206d270 → 0x42002c04 → 0x403760fc`. Same ESP reset routine as the UI (`0x421595a0`, `0x421596cd`). |
| `00` | Clear the unknown-mode counter. Increment `0x3fcb0970`, poll every 20 iterations, call `StartSlaveAutoUpg` at count 200, then move to state 3. A single latched zero followed by silence can get this far. | `0x4206e54c–7d`, `0x4206e5d0–f5`. |
| `01` | Clear both counters and take the normal power-on branch, state 1. | `0x4206e54c–51`, `0x4206e5ff–670`. |

`AppRideManageTask` calls the state machine then delays 10 ticks
(`0x42066a84–97`). At the inferred 1 ms tick, allow roughly 200 ms
between polls, 2 s from observing mode 0 to starting a file search and
10 min of unknown mode to an ESP restart. These estimates exclude other
work and scheduling delays. No evidence this restart forces the nRF into
its loader. A loader that replies once then exits before the file search
finishes would satisfy the detection logic and still fail recovery.

Cross-check across the three decoded N73 releases (addresses hex). Each
has the `FF` initializer, `24 01` receive store, separate mode ≥2 branch,
59,999 and 199 comparisons and automatic-upgrade call. Timing above is
derived from the 1.967 task only.

| N73 | Mode byte / payload offset | Store `p[5]` | Mode ≥2 split | Compare against 199 / load auto-upgrade target |
|---|---|---|---|---|
| 1.729 | `3FCA7918 / 65A32C` | `4219EBB7` | `42066EE8` | `42066F50 / 42066FAC` |
| 1.967 | `3FCA82F4 / 6CD368` | `421C4F23` | `4206E510` | `4206E574 / 4206E5D0` |
| 2.110 | `3FCA8660 / AEB6A0` | `421E8A5F` | `42070594` | `420705F8 / 42070654` |

### Which file and which sender?

`StartSlaveAutoUpg` passes version 0 to `GetUpdateFile` at
`0x421cf1aa–b4`. That routine (`0x4223ede4`) references `/sdcard/APP` at
`0x4223ee98`, `TMP_` at `0x4223ef7d`, and a fallback to the latest directory
when version lookup fails at `0x4223f0dd`. It skips names containing
`TMP_`, splits directory names on `_` and compares the second field
with the decimal version string. It tracks the greatest name in the
matching set and the greatest eligible name overall (`0x4223ef7d–f08e`).
In the selected directory, it extracts digits from the first underscore
token and stops at the first matching file (`0x4223f23c–34d`). The
`606V2 ... V1.300` log is misleading here: the guard at `0x4223f355–5b`
calls `0x42038c68`, which returns zero in this build, skipping that test.

On failure the caller also tries
`GetLatestSlaveFile` on `/sdcard/APP` (`0x421cf21d–2d → 0x4223f4ec`).
It descends into subdirectories (`0x4223f6ec–700`). String comparisons
at `0x4223efd3–f029` and `0x4223f775–785` do not establish semantic
version ordering or the newest candidate across all directories. Preserve
directory enumeration order in any replay. In the recursive fallback, the
8-bit digit accumulator `a5` appears to initialize **once per directory**
(`0x4223f5c6`), then carry between file entries (`0x4223f73d–57`,
`0x4223f81c–24`). For example, parsing `N73` then `N74` this way produces
`(73×100 + 74) mod 256 = 206` for the second token. The primary search
resets its accumulator on the file branch (`0x4223f23c–48`). Treat the
fallback as potentially order-dependent even for distinct node prefixes.
There are explicit
`Not Find Slave MCU file!` paths (`0x421cf129/0x421cf2a9`), an upgrade path
`0x421cf3d5`, and HTTP slave-version comparisons `0x421f8f53/0x421f9013`.

**An already-running loader still has to participate.** A successful
lookup sets the pending byte at `0x3caa94bc+7` (`0x421cf218–1a`,
`0x421cf2ca–cc`). The worker consumes it, sets `0x3fcb1716` and passes
the selected path at `0x3caa9544` to `0x42240344` (`0x421cf380–86`,
`0x421cf3f0–400`, `0x421cf42a–3b`, `0x421cf57d–8b`). Return `−7`
keeps the worker active (`0x421cf606–10`). From fresh sender state 0 the normal path is
file preparation → state 1 → `24 00` → wait in state 2. The startup
mode-0 response cannot itself advance to file information; that requires
the distinct operation-0 reply described above. No separate blind data
transfer on silence was identified.

**Factory menu is downstream of the normal handshake.** N73 1.967 takes
the manual power-on branch (§5) before checking a factory flag and
accumulating A, B and C long events in a bounded loop
(`0x4206e8ed–ea8d`, `0x4206ec2c–73`). The flag is consumed if present.
This is separate from the standalone B+C handling on the nRF. The strings
`FactoryData Reset?` / `PRESS B TO RECOVERY` belong to the data reset
dialog (`0x420a6584–65bc`). The separate `FACTORY UPDATE TEST` dialog at
`0x420a6846–6968` even uses the older `52810Ver:` label. Its controller
looks for nodes **73 then 74** via `GetUpdateFile`, then a touch-panel file
(`0x420a1d15–5d`). A hit routes to `StartUpg(0)` at `0x421cef6c` using
the usual master/slave paths. No forced Nordic reset or alternate receiver
was identified here. Do not use these menus for acquisition (§11).

Neither the first 32 bytes of either N74 package or decoded application nor
`NRF52832_APP` occur verbatim in any of the three decoded N73 applications.
Other storage or encodings are possible.

**Implication:** stock may reflash from staged files under some conditions.
There is no evidence of a guaranteed embedded rescue image, or of unconditional
reflashing solely because a version differs. Preserve eMMC `APP/`, `LOG/`,
`BOOT/` and the two product records privately if available. Record exact
directory order, names, sizes and hashes. R has no such updater.

**Separate staging paths.** The file-type table starts at N73 1.967
`+0x111c98`, with a 32-bit type followed by a 96-byte field including the
directory. The first path offsets in N73 1.729, 1.967 and 2.110 are
`+0xe910c`, `+0x111c9c` and `+0x137ea0`; C606 N21 1.956 has the same
mapping at `+0xc280c`. Types **0** (boot) and **1** (protocol stack)
both select `/sdcard/BOOT`, **2** (application) `/sdcard/APP`, **10**
`/sdcard/CONFIG`, **18** `/sdcard/LOG`. Compare OnelapFit
`ConstFileType.java:6–10,29,44,65` with the `100 × type` path lookup
in `FileListExp` (`0x421cdda0–b5`) and `0x421e0d3c–57`. This is an
ordinary FAT directory, separate from eMMC hardware boot partitions.
Startup `0x4200c143 → 0x420380d4 → 0x42036bd4` walks 50 paths, calling
`CheckDir` (`0x4200e838`) to create missing directories. An empty BOOT
folder provides no evidence that a bootloader was ever delivered. The
`_b.bin` string at `+0xae2c` is used in ride-book processing at
`0x4203e648`; it does not identify a firmware catalogue naming rule.

**Can N73 1.967 install a BOOT file?** No such path identified. The
observed updater is application-only. Three separate checks support this:

1. **Receive.** At `0x421ca2c6–cf` only type 2 enters versioned
   `APP/TMP_<version>` staging. Types 0 and 1 follow the general
   `/sdcard/TMP/TEMP_<name>` and table-selected destination path
   (`0x421ca450–4df`). The type is copied to context offsets 0 and 180
   (`0x421ca60e–11`). Completion tests for 2 again (`0x421cb940–49`).
   For 0/1 it takes `0x421cc064–67 → 0x421c95c4`, counts a completed file
   and can notify the dispatcher (`0x421c9a74–7a,0x421c9ad9–afa`).
   The dispatcher returns for both via `0x4204fd21 → 0x4204fece`.
2. **Select.** `StartUpg` calls the APP lookup above for both nodes
   (`0x421cef9d,0x421cf093`); the automatic fallback also searches APP.
   The transfer counters track files, not separate boot and stack installs.
3. **Transmit.** The worker calls `0x42240344 → 0x4223e494`. The initializer
   writes 2 and 0 at context offsets 20 and 24 (`0x4223e500–06`).
   `0x4224004f–6b` copies these to request offsets 12 and 16, then
   `0x4223ec28–44` serializes their low bytes as `25 02 00 …`. The first
   field must match in the reply (`0x4224026a–81`). This inner `02` is
   independent of the outer UART frame type. No alternate component
   assignment was found. The receiver's own capabilities remain unknown.

Preserve any existing BOOT contents as evidence. A file appearing in
that directory would establish storage only. Do not stage files to test it.

### Identifying the companion from an existing stock export

N73 1.967 provides two leads that require no new update or UART command:

- Look in existing logs for `MasVersion:` and `SlaVersion:` together
  (`0x4203bd46–db`). `0x42063230–56` converts the identity page (§4)
  to four bytes at `0x3fca3e48`: `p[7], p[8], p[9] % 10, p[9] // 10`.
  The initial companion bytes in the ESP image are all zero. The firmware
  formats the last three in reverse order, e.g. `SlaVersion:1.142`.
- `CheckFirmUpdateInfo` copies eight bytes from that address to the product
  record at `+0x130` on first use or change (`0x4203bb5c–6d,0x4203bc7c–8f`).
  The record pointer is at `0x3ca70f6c`. `ProductInfoLoad` and
  `WriteProductConfig` (`0x420393e1–43f`, `0x42038e10–f15`) use
  `CONFIG/ProductInfo.config` and `CONFIG/ProductInfo.bak` on eMMC.
  For the 368-byte layout, check LE32 `1` at `+0x168` and `AA555AA5`
  at `+0x16c`. At `+0x130` expect `00 2A 01 01` for N74 1.142 and
  at `+0x134` expect `01 43 09 01` for N73 1.967. **Observed on the
  owner's eMMC:** `00 38 01 01 01 43 09 01` in both copies. `38` hex
  is 56 decimal. The resulting **1.156 / 1.967** matches the identity
  emitted by the separately retrieved 1.156 application in emulation and
  the hash-verified installed ESP build.
  Check both copies privately. A missing, blank, stale or disagreeing
  record cannot establish the installed version. A matching cache still
  does not give the loader version, radio stack ID or an nRF flash backup.

`CheckSPUVersion` separately parses `UV…-MV…-SV…` names under `/sdcard/APP`
and compares both component versions (`0x4203bc94`, `0x4203be79–e9`).
It can persist the combined product version and delete a matched file
(`0x4203bf44–61,0x4203bfe9–ef`). Treat such names as package metadata.
Do not create test files on the device. §11 covers the separate eMMC read.

Offline checks for the decoded N73 1.967 and either N74 **application**.
The version check uses a synthetic record. For a private file export,
inspect only the returned versions; the surrounding record may identify
the device.

```python
def cached_versions(record):
    if len(record) != 0x170 or record[0x168:] != bytes.fromhex("01000000 A55A55AA"):
        raise ValueError("unrecognized product record")
    def version(b):
        _, minor, digit, major = b
        if not any(b[1:]) or minor > 99 or digit > 9:
            return None
        return f"{major}.{digit}{minor:02d}"
    return version(record[0x130:0x134]), version(record[0x134:0x138])

def check_recovery_evidence(esp, app):
    assert esp[0x6cd368] == 0xff
    assert esp[0x115dd4:0x115ddc] == bytes.fromhex("24 01 FF FF 00 FF FF FF")
    assert esp[0x6c8ebc:0x6c8ec4] == bytes.fromhex("00000000 01430901")
    offset, version, tail, wire = {
        73756: (0x119c7, "1.142", (577, 28), 89335),
        73596: (0x11917, "1.156", (575, 124), 89121),
    }[len(app)]
    hw, minor, primary = app[offset:offset + 3]
    record = bytearray(0x170)
    record[0x130:0x134] = bytes([hw, minor, primary % 10, primary // 10])
    record[0x134:0x138] = esp[0x6c8ec0:0x6c8ec4]
    record[0x168:] = bytes.fromhex("01000000 A55A55AA")
    assert cached_versions(record) == (version, "1.967")
    packets = (len(app) + 127) // 128
    assert (packets, len(app) - 128 * (packets - 1)) == tail
    assert len(app) + packets * (13 + 14) == wire
```

## 3. Handoff, failure and recovery

**N74 handoff, high confidence up to the jump.** `0x3cb44` receives a pointer
to `p[1]`. Operation 1 echoes `p[2:4]` through `0x3cb1c/0x3cb84`, returning
mode 1. Operation 0 queues **`p[7]`** at `0x3cb62–68` (pointer plus six).
`0x3cd70 → 0x3c354` saves it, runs teardown at `0x38930` (UART, calendar,
battery, queues, radios and lighting), then starts a `0x1000`-tick timer via
`0x3aa88` (~250 ms). Callback `0x3aaac → 0x3c36c`:

1. Clear/set retained flags through SVC `3D/3C`, register 0, value `B1`.
2. Fetch the 60-byte record at `0x2000ff08`, shut down stack/timers, store
   `A5A5A5A5` at record `+4` and the argument as a word at `+8`, copy back
   (`0x3c468/0x3c480`, scratch `0x2000aed8`).
3. Disable interrupts, clear eight NVIC enable/pending banks, load MSP and
   entry from addresses 0 and 4, reset CPU masks and transfer (`0x3c3ac–e0`).
   This is a **warm jump**. It does not assert `SYSRESETREQ`. The target
   may be an MBR that chooses what to execute next.

The handoff stops the application UART and restores both P0.08 and P0.09
to `PIN_CNF=2` (`0x39ba4 → 0x3c0f4 → 0x3defa`). The receiving code must
configure communications again. The teardown does not call the usual
output shutdown sequence `0x392aa`. This is consistent with preserving a
powered host across a cooperative update. A reset or a flat cell can
produce different pin states. In particular, the §5 B+C sequence and
subsequent event 2 use an ordinary system reset with no matching request
marker write on that path. Both key handling and warm handoff depend on
the application running.

The application also checks the retained magic on startup at `0x3956a`,
clears reset information and the fault record, and posts event `0E`. The
power-on exchange clears the retained magic. The separate UICR check in §8
has a different purpose. None of these branches demonstrates forced loader
entry from power-off. The loader, MBR routing and reset-time pin sampling are
outside the recovered application.

**1.156 cross-check:** `0x3cafe–b04 → 0x3cd0c → 0x3c2e4` still queues
`p[7]`. UART release `0x39b00 → 0x3c050 → 0x3dec6` restores both pins.
Timer `0x3a9e4 → 0x3aa08` leads to `0x3c2fc`. The record remains at
`0x2000ff08`; its scratch copy moved to `0x2000af08`. Startup recognition
`0x394c6–ea` and clearing at `0x3892c–334` agree with the earlier build.
No operation-0 reply, dedicated handoff WDT reload or system reset was seen
on the emulated application path. The receiving code remains unobserved.

### Replaying the 1.156 handoff

Run [handoff156.py](handoff156.py) from the repository root with Unicorn
2.1.4 in an isolated Python environment. Supply the decoded application
from §1 privately. The script rejects a different digest and disabled
assertions. It has no device or network interface.

```sh
python -B docs/research/handoff156.py /path/to/N74_V1.156_A.payload
```

**15 offline cases passed, 2026-12-28.** This runs the application scatter
loader and selected initializers, UART byte assembly, queues, RTC1 handler
(`0x315dc`), timer library, scheduler and handoff instructions. The harness
supplies ticks and events, models a running WDT and enabled stack, and
substitutes SVC results, peripheral I/O, delays, critical sections and
selected teardown calls. Only vectors 0/4 are supplied below the app.
The harness stops on arrival at the synthetic PC; the vector page is
non-executable. There is no model of reset routing, watchdog expiry,
physical rails or interrupt preemption.

| Stimulus | Result and consequence |
|---|---|
| Start in state 5 or 3, supply the §2 operation-0 frame | UART callback cleared and both pin configurations set to 2 before the marker changes. With synthetic time `68000000` hex and 3900 mV, teardown saved `68000002` and 3,900,000 in their respective records. The modelled GPIO OUT latch was unchanged across the handoff. This cannot prove continuity of ESP power. |
| Expire the timer at tick 4096, withhold scheduler dispatch until 8192 | The interrupt posts work through `0x40588 → 0x33160`. Only dispatch via `0x33200 → 0x40234 → 0x3aa08` sets the flags and jumps. The 250 ms is a timer interval, not a deadline for the loader to reply. Starting at `0xfff800` also worked across RTC wrap to `0x000800`. |
| Arm recurring service at tick 0 and request handoff at 0, 12,288 or 15,000 | At 0 no further feed. At 12,288 (same expiry) and 15,000 (service due first), `0x399b8` ran and RR0 was reloaded at 16,384 before the jump. This order is for the tested queue and dispatch schedule. Do not assume a fresh watchdog period at entry. |
| Return error 8 from one SVC at a time, initial GPREGRET `02` | Clear failure (`3D`) and set failure (`3C`) each called `0x33032` and continued. Modelled GPREGRET ended at `B3` and `00` respectively. Stack-disable failure (`11`) returned through `0x3e526` and its result was ignored at `0x3c322`; GPREGRET was `B1`. All three still wrote the same RAM markers and jumped. These injected responses establish caller behaviour only. |
| Manually enter startup check `0x394c6` with and without the magic, reset reason 4, synthetic fault record | With magic, reset reason and the 64-byte fault record cleared, state became 5 and the power exchange cleared only the magic within the request pair. Without it, state stayed 1 and the reason and fault record survived this check. This assumes the application has already been started. |

For the simulator, model UART release, timer expiry, scheduler dispatch,
GPREGRET, retained record and actual loader response separately. In
particular, the RAM magic can be present with no DFU bit set. The observed
application reads the magic even without evidence that the loader ran.

### Watchdog and transfer time

`0x303f0 → 0x35a98` contains fault capture, loops and an AIRCR
reset path at `0x35bc0`. The main loop records reset information at
`0x2000ffc4` (`0x36fe0`). The watchdog is configured at `0x3c120` from
`0x418d8` (10,000 ms, configuration 1, IRQ priority 6); `0x3f654` programs
327,680 ticks and `0x3f638` starts it. It is fed immediately at startup
and once per second (`0x39bd8`, `0x39abc → 0x39a76 → 0x39bd4 →
0x3c114`). UART wait loops also feed (`0x3c08c`, `0x40e08`). No unconditional
final reload is evident before the jump. A stuck application could keep feeding
the watchdog. A watchdog reset alone does not establish fallback.

**Failure handling changed in 1.156.** In a replay with error `0x1234`,
the application error helper in 1.142 (`0x3306c → 0x3303c`) requested a
system reset. Its 1.156 counterpart (`0x33032 → 0x3302c → 0x33048`)
recorded details at `0x2000a914`, re-enabled interrupts and **returned**.
For example, if arming the state-6 timer fails, `0x38acc` branches to
this helper. Test that case separately from a HardFault. A live watchdog
feed and a logged error cannot be taken as proof of forward progress.

The 1.156 HardFault path (`0x303e0 → 0x35af4`) still requests reset at
`0x35c24`. The watchdog IRQ (`0x31a2c`) now calls `0x330a4` before
checking the event. Both capture paths attempt to save clock seconds
at fault word 6 (`0x2000ffc8`) and eight stack words at `0x2000ffcc`.
The replayed HardFault saved `0x68000002` for input time `0x68000000`;
1.142 saved `FFFFFFFF`. Completion of the watchdog capture before
hardware reset remains unverified.

At 115200 8N1 the 577 data requests alone cost `(73756 + 577×13) / 11520`
= **7.05 s**. With at least six payload bytes per well-formed stop-and-wait
data reply, the two-way minimum is **7.75 s**. The corresponding 1.156
figures are **7.04 s** and **7.74 s**. This excludes handoff, file
info, flash work, scheduling, retries and final mode query. The inherited
watchdog may already be partway through its period. Establish how resident
code services it or resets during transfer; the nominal 10 s period is
neither a guaranteed recovery window nor a maximum transfer duration.

### Reset boundaries and watchdog ownership

The following comes from the [nRF52832 POWER reset table](https://docs.nordicsemi.com/r/bundle/ps_nrf52832/page/power.html)
and [WDT specification](https://docs.nordicsemi.com/r/bundle/ps_nrf52832/page/wdt.html)
for ordinary operation. It describes hardware **before subsequent code
changes it**. It does not predict which program the loader chooses.

| Path | Running watchdog | GPREGRET | GPIO |
|---|---|---|---|
| Vector jump as above | Continues | Retains the software-written value | Left as configured by outgoing code |
| Software or CPU lockup reset | Continues | Retained | Reset |
| Watchdog expiry or pin reset | Reset | Cleared | Reset |
| Power-on or brownout | Reset | Cleared | Reset |

Thus a watchdog timeout can lose `B1` **and** release power-control pins.
RAM validity is a separate question; validate retained records before use.
Capture cumulative `RESETREAS` before clearing it. A branch adds no reset
cause. Check silicon revision for [pin-reset erratum 136](https://docs.nordicsemi.com/r/bundle/errata_nrf52832_rev3/page/err/nrf52832/rev3/latest/anomaly_832_136.html)
and [System OFF erratum 213](https://docs.nordicsemi.com/r/bundle/errata_nrf52832_rev3/page/err/nrf52832/rev3/latest/anomaly_832_213.html).
System OFF requires its own retention tests.

**Nordic reference, different target configuration.** The SDK's
[GPREGRET SVC numbers](https://github.com/carlosaldea/Nordic-SDK-17.1.0/blob/c9b2924b060110e869a203ce837a3c2c4eaf6deb/components/softdevice/s132/headers/nrf_soc.h#L154-L169)
and [DFU start constant](https://docs.nordicsemi.com/r/bundle/nrf5_sdk_v17.1.1/page/group_nrf_bootloader_info.html)
fit `3D/3C` and `B1`. The [reference MBR](https://docs.nordicsemi.com/r/bundle/sds_s132/page/sds/s1xx/mbr_bootloader/bootloader.html)
looks for a loader address at `0xFF8`, falling back to UICR `NRFFW[0]`.
The loader can decide how to interpret the request. The SDK's
[WDT helper](https://github.com/carlosaldea/Nordic-SDK-17.1.0/blob/c9b2924b060110e869a203ce837a3c2c4eaf6deb/components/libraries/bootloader/nrf_bootloader_wdt.c#L50-L121)
detects a running timer, reloads and schedules periodic feeds. Its loop
bound deserves review for RR7. None of these similarities identifies the
installed stack or guarantees that Magene uses Nordic DFU.

**Replacement startup contract (proposed).** Take ownership before slow
runtime or radio initialization. Reserve `[0x2000ff00,0x20010000)` from
stack, heap and startup clearing on this RAM geometry. Audit startup code
for automatic UICR changes. Read `RUNSTATUS`, `CRV`, `CONFIG`, `RREN` and
`REQSTATUS` directly. If running, configuration is locked; complete one
reload immediately by writing `0x6E524635` to every enabled `RR[0..7]`
when ownership transfers. Driver variables initialized to zero do not
describe inherited hardware. `REQSTATUS` reports outstanding channels,
not time left. If stopped, configure once. `CONFIG=1` runs during sleep;
the nominal interval is `(CRV+1)/32768` seconds. After `TIMEOUT` there
are at most two LFCLK ticks with the interrupt enabled. Do no recovery
work there. Require bounded progress during startup, normal service and
teardown. Reload immediately before a qualified handoff and measure the
time to the next confirmed reload, including verification and activation.

**A precedent on different hardware (nRF52).** A separately recoverable installer, a verified
known-good image, journaled install progress and a trial with positive health evidence are the
transferable design; the main application must enforce its trial deadline, and a test should
stop that work while the watchdog feeding continues. Watchdog service alone can keep a stalled
receiver alive indefinitely. No space for such an installer has been established on the C706.

### What further offline evidence could settle

**Search performed:** inspected the three N73 payloads, both N74 builds, OnelapFit
v1.8.2 (3,998 entries) and its `assets/ble_web_pack.zip` (511 entries).
Checked unpacked entries ≥64 bytes for package magic, `NRF52832`, `N74_V`,
and plausible 16-word Nordic vector tables (aligned initial SP in the
64 KiB RAM range, odd reset pointer in flash, remaining handlers odd in
flash or empty, at least one other handler). Only the two N74 applications
at `+0` passed the vector test. A shorter 1.142 four-word match at `+0xa2c0` is followed by Thumb
instructions at `0x3a2d0`, inconsistent with a second vector table. This
search cannot exclude other encodings, unusual vectors, or components
distributed separately. No resident receiver was identified.

Also checked [Magene Utility 1.9.0](https://version-oversea-mix.wattp.net/packages/MageneUtility-v1.9.0.apk)
(797 entries, SHA-256 `a88e1358c7ca8032f678a77024d0b86fd57a114b7cc9b086acb2eb75205c027b`).
No matching vector table, package magic or `N74_V` filename was found.
References to Nordic chips and code for handling firmware archives are
present in the client. They do not supply the target-side firmware.

**BLE lead, unverified on C706:** the Android app can recognize some
devices *already* in a recovery mode. For existing captures, check for
`74_B_…` and six manufacturer-data bytes `VV 6B 00 4A 00 CC` after the
company ID (`VV` protocol nibbles, `CC` configuration). Inspect the same
peripheral's `CC05/CC06` notifications and any logged
`/fitness/firmware/boot/commandReceive`. Correlate with a node record
reporting manufacturer 107, node 74, boot bit set. A product-wide boot
flag can refer to any node. The stock application name `74_…` is distinct;
ordinary product model 74 also denotes H303 in the APK. No advertisement
or direct BLE restore has been observed from this unit. Even a confirmed
BLE path would need independent entry and would not prove UART recovery.

APK references (JADX): `SRAPManufacturerSpecificDataHandler:68–106`,
`BleManufacturerBytesProduct:145–177`, `SRAPDeviceNodeOTAScanViewModel:415–421`,
`SRAPNodeOTAScanFilter:25–28`, `SRAPBleManager:3232–40`,
`SRAPBootBleManager:646–81`, `ReportLog:997–1028`, `assets/device_defines.json`
lines 196–200. These identify search terms, not a reason to start an update.

**Which catalogue does the phone use?** OnelapFit 1.8.2 assigns C706
SPU 50 to the C606 web interface (`dynamic_ble_device.json:918–943`).
Normal native and web flows query product versions with the node inventory
(`SRAPBleManager:2417–2470`, `c606.8d6080c7.js` modules `2934`, `b1e9`).
Direct boot recovery reads the BLE firmware revision and calls exactly
the §1 single-node endpoint with manufacturer, node and version only
(`SRAPBootBleManager:535–585`). `SRAPBootOTARepository:46` sets `boot=true`
**after** lookup. Both download adapters request application file type 2
(`OTADownloadFileTransformAdapter:18–19`, `ConstFileType:6–10,44`).
Region and format arrive with the descriptor. No bootloader selector or
filename substitution was identified. An electronic shifting test activity
lists `BOOT 0` and `PROTOCOL_TASK 1` for externally supplied files. The
transfer method **rejects type 0** as unselected (`fileType <= 0`) before
calling the repository (`SRAPLocalTransportViewModel:190–215,335–342`).
Type 1 passes that guard; stack delivery was not demonstrated.

**Distinguishing BLE transports in existing evidence.** OnelapFit
`BaseSRAPNodeFairOTA:759–772` selects SRAP, standard Nordic DFU or a
modified client for UDFU/MDFU in the electronic shifting code. Both
OnelapFit (`com.kai.dfu.dfu.SecureDfuImpl:93–98`) and Utility
(`no.srap.android.dfu.SecureDfuImpl`, static initializer) contain the
modified Nordic-style command/data object client. Its default UUIDs use
`8ce5XXXX-0a4d-11e9-ab14-d663bd873d93`, with `0001` service, `0002`
control point and `0003` packet. Its archive reader supports bootloader
and SoftDevice components. No C706 descriptor selecting this client
was identified.

The **same UUID base** occurs twice in each N74 application. The alternate
GATT server actually registers `CC01` and `CC02–04` (§8). The phone's
`SRAPBootBleManager` looks up `CC01` and `CC02–06`, conditionally subscribes
to `CC05/06`, and can return success from `isRequiredServiceSupported`
even when these are absent (`:650–692`, `ConstBLE:115–119,151`).
N73 1.967 itself contains `CC01,CC04–07` at `+0x69933c–938b` and
`DD01–03` at `+0x6cd87a–d8b5`. Neither the UUID base nor `CC01` alone
identifies the Nordic loader. Record the complete UUID set, advertising
identity, responding node and boot state separately.

Related products also differ: an [L508 radar discovery log](https://github.com/zacharyedwardbull/pycycling/issues/20)
shows Nordic buttonless DFU (`FE59`, `8ec90003…`); an [L308 light report](https://github.com/mchardysam/magene-l308-taillight/blob/346da4577e6980b48b50f7f02e387280c165a812/spec/L308-ble-protocol.md)
lists an SMP service (`8d53dc1d…`, `da2e7828…`). Neither observation
establishes a shared C706 loader, supported stack update or RAM reader.

### Loader attribution and acquisition

**Can the ESP RAM-reader technique be repeated on the Nordic?** No
supported route was found on the sealed C706. The ESP's ROM downloader
ran the §11 reader on the ESP CPU. The Nordic has separate memory.
[Nordic states that the nRF52832 ships blank](https://devzone.nordicsemi.com/f/nordic-q-a/50219/how-to-flash-the-nrf52832-over-uart);
UART loading requires resident firmware support. The ability to execute
from SRAM supplies neither a transport nor an entry command. The §3 jump
loads the PC from address 4, with no caller-selected execution address.
The phone's `ReadMemoryCommand` sends a fixed `40 6D` hex with no address
or count; `ReadMemoryProduct.create(byte[])` ignores its argument and
`DeviceUtils:834–836` calls it to read available storage. No evidence of
ESP-to-Nordic SWD wiring, a RAM download-and-run command or a supported
arbitrary flash export was found. A firmware update would put the running
application at risk before the backup exists.

**Working hypothesis:** a Magene-specific receiver built on Nordic
components. An SDK-derived bootloader with a custom transport and a
separately written loader using Nordic MBR/SoftDevice services both fit.
There is strong evidence for the protocol family and little evidence to
choose between those two internal designs.

- The SDK 17.1 [S332 nRF52832 linker example](https://github.com/carlosaldea/Nordic-SDK-17.1.0/blob/c9b2924b060110e869a203ce837a3c2c4eaf6deb/components/softdevice/s332/toolchain/armgcc/armgcc_s332_nrf52832_xxaa.ld#L8-L9)
  starts flash at exactly `0x30000`. This supports the ANT + BLE stack
  hypothesis. Its example RAM origin differs and its length is unsafe as
  a production slot definition. A stack match cannot identify a loader.
- The GPREGRET convention is shared by several loaders. Compare Nordic's
  [Secure serial DFU](https://github.com/NordicSemiconductor/pc-nrfutil/blob/master/nordicsemi/dfu/dfu_transport_serial.py#L64-L167)
  (SLIP, objects and CRC32) and [legacy serial DFU](https://github.com/NordicSemiconductor/pc-nrfutil/blob/0_5_2/nordicsemi/dfu/dfu_transport_serial.py#L232-L268)
  (SLIP and reliable HCI) with §2. The stock ESP speaks neither directly.
  A standard Nordic host tool is therefore a poor choice for this UART.
  Separate BLE DFU support remains an open question.
- **Independent C606 observations:** the closed [cycling PR 351](https://github.com/patrikduksin/cycling/pull/351)
  includes a [sender](https://github.com/patrikduksin/cycling/blob/e162e27331e24178a3c048660adcf426e1af8941/devices/c606/src/drivers/companion_update.rs#L112-L184)
  agreeing on the `24/25/26` sequence, fields and acknowledgments. The
  [stock experiment](https://github.com/patrikduksin/cycling/blob/e162e27331e24178a3c048660adcf426e1af8941/devices/c606/research/companion-update.md#L46-L70)
  lost USB near transfer end and saw a healthy companion after main power
  returned. In [subsequent tests](https://github.com/patrikduksin/cycling/blob/e162e27331e24178a3c048660adcf426e1af8941/devices/c606/research/companion-custom-trial.md#L3-L22),
  a one-byte change to N22 transferred successfully but yielded 30 s
  of silence; a host guard restored stock. A build-date edit also failed
  to start, while an intact older release ran. The exact check is unknown.
  These observations concern the **C606 nRF52810**. They show why a packet
  ACK, permission to boot and a healthy application need separate tests.
  They do not establish C706 acceptance, automatic rollback or recovery
  from an accepted application that wedges.
- **Other cycling computers.** Independent [CC700 Pro disassembly](https://github.com/daniellawrence38/cycling3000/blob/98635169a4cd71145314c09efe8f1e3e9e916598/docs/RE-FINDINGS-2.md#L240-L275)
  reports the same initial `FF`, 20/200/60,000-pass polling, upgrade and
  restart thresholds and `24/25/26` reply queues. OpenCC600 reports
  [raw version tuples](https://github.com/enavarro222/opencc600/blob/90eaa062624cbb52030501faab8847b0f52dfff7/docs/CC700.md#L188-L193)
  `1.2.16` and `1.8.17` for CC600 and CC700. The §2 conversion gives
  [their logged versions](https://github.com/enavarro222/opencc600/blob/90eaa062624cbb52030501faab8847b0f52dfff7/docs/CC700.md#L114-L124),
  1.602 and 1.708. These are cross-checks of the host protocol only.
- **Factory versus field distribution.** Magene's [manufacturing diagram](http://reportdocs.static.szse.cn/UpFiles/rasinfodisc1/202605/RAS_202605_291805FFCE8B120FEF4A2B8D45F577CA57FFAD.pdf#page=129)
  for smart bike computers (prospectus, printed page 1-1-128) shows
  board programming (`PCBA烧录`) before assembly and functional testing.
  It gives no chip-specific programming interface or recovery bundle.
  [C606 USB storage notes](https://github.com/HighwayStar/c606-oss/blob/ec9f1ee6ef88bda847091ef94180399831e63f87/docs/HARDWARE.md#L373-L395)
  list BOOT and name APP files. No BOOT child is identified. The Chinese
  and English service material and public project archives checked yielded
  no matching N74 resident image or documented independent entry procedure.

**Evidence to seek, in order:**

1. **Completed on this unit (§11):** product records supplied the version,
   both staging directories were empty and no eligible dated log was found.
   Apply the same checks to any existing authorized `LOG/`,
   `CONFIG/ProductInfo.*`, `BOOT/` and `APP/` exports from other units (§2).
   Classify files by decoded component, address range, vector table and
   descriptor. A package covering only the known application is insufficient.
   The N74 error transfer (§4) exposes a bounded record. No documented
   general Nordic flash readback over the ESP UART has been identified.
   Correlate versions, `Get Slave Work in 0`, selected file, actual
   transfer and `Slave MCU Upgrade Success!` by boot session. Distinguish
   a cold boot from a preceding application handoff. Logs may be incomplete.
2. Ask [Magene support](https://www.onelap.com/faq.html) for a matching
   C706 P0101366 node 74 factory/service image, supported read-only export
   or service procedure. Include region, board revision and version pair.
   Request the loader revision and hash and documentation covering
   reset vectors, MBR routing, resident loader, stack FWID, UICR and
   settings layout. Confirm hardware and loader revisions. Trace cold
   reset, ordinary reset, watchdog and warm handoff separately. Check
   whether an external input is sampled **before** launching even a valid
   app, which pins and rails are enabled, and for how long. Establish the
   supported image policy and whether third-party images are permitted.
3. For an **already accessible matching donor** with authorized readback,
   use read-only SWD if enabled. This is an evidence source outside the
   closed-case workflow. Record part, variant and flash geometry first.
   Preserve two identical reads of flash and the relevant UICR settings
   privately. Stop if access is locked or a tool offers recovery, unlock,
   erase or programming. Never use those operations for acquisition. Keep
   the owner's sealed device out of this step.
4. For a vendor image or authorized dump, preserve addresses and gaps.
   Examine [MBR words](https://github.com/carlosaldea/Nordic-SDK-17.1.0/blob/c9b2924b060110e869a203ce837a3c2c4eaf6deb/components/softdevice/mbr/headers/nrf_mbr.h)
   `0xFF8` and `0xFFC` and UICR `NRFFW[0:2]`. Validate the referenced
   vectors against actual flash and RAM. For a compatible Nordic layout
   with SoftDevice base `0x1000`, check the [info structure](https://github.com/carlosaldea/Nordic-SDK-17.1.0/blob/c9b2924b060110e869a203ce837a3c2c4eaf6deb/components/softdevice/s132/headers/nrf_sdm.h)
   at `0x3000` (size at +8, FWID +12, variant +16, version +20, subject
   to structure length). Confirm against the matching SDK. Check upper
   pages for coherent [DFU settings](https://github.com/carlosaldea/Nordic-SDK-17.1.0/blob/c9b2924b060110e869a203ce837a3c2c4eaf6deb/components/libraries/bootloader/dfu/nrf_dfu_types.h#L306-L331)
   and backup before assigning slot boundaries.
5. With that code, replay each path offline with mocked UART, flash and
   reset state. Interrupt each erase, program and commit stage, discard
   volatile state on power loss, then restart from reset vectors. Verify
   recovery accepts a known-good stock image without executing the failed
   app. A simulator containing only our own model of the loader would
   assume the very behaviour under test.
6. Obtain board-level evidence for ESP power, reset, UART and storage
   continuity. A schematic can show the connections. Actual brownout,
   battery and interruption behaviour need vendor qualification evidence
   or a recoverable spare of the same revision. Leave the sole unit intact.

### Release criteria

**Release gate:** every row remains open. Evidence must come from loader
documentation, authorized inspection or controlled qualification on a
recoverable spare. No destructive tests were performed.

| Failure case | What would qualify closed-case recovery |
|---|---|
| Image acceptance | Known board revision, stack/FWID, permitted custom-image format and loader policy, matching known-good stock restore package. |
| Empty, partial or invalid app after interruption | Cold entry and complete stock restore through an independent loader, including interruption during erase and commit. |
| Valid app crashes, hangs, keeps feeding watchdog, or disables UART | Entry before or independently of application execution, with measured timeout and retry behaviour. |
| ESP absent, replaced or rebooting | Demonstrate which circuit keeps ESP, UART and storage powered; recover the host independently and re-enter the nRF loader. |
| Cable bounce, flat cell, USB-only or loss of charge during transfer | Measured safe refusal or recoverable interruption, independent cell protection and known rail states. |
| Stock restored with old update directories | Known file selection and compatibility behaviour, repeatable cold boot, verified versions, keys, sensors, charging and shutdown. |

ESP ROM download, an application key chord, BLE support in an application,
or SWD on an opened spare cannot individually establish the requested guarantee.

## 4. Runtime UART specification

**Physical:** H C706 UART2 ESP TX GPIO42 → nRF P0.08 RX; ESP RX GPIO41 ←
nRF P0.09 TX. N73 1.967 independently confirms logical port 1 at 115200,
RX/TX buffers `0x400/0x108` (`0x4200c068–77`), mapping to UART2
with TX 42 and RX 41 (`0x42052106–0b`, `0x420521e0–e9`). N74 `0x418e4`
words `8,9,FFFFFFFF,FFFFFFFF,0,01D7E000`;
`0x3c0a8 → 0x33344`, reorder `0x333a4–aa`, TX/RX PSEL `0x33502/06` or
`0x3358a/8e`. 115200, 8N1, no flow control. Nordic-side board continuity
and unpowered leakage remain unmeasured. GNSS has a separate ESP UART.

```text
offset    0   1   2   3   4     5     6 …       N+2    N+3
          A5  N   6F  F1  type  cmd   payload   crcLo  crcHi
N = len(payload) + 4; total = N + 4; p[0] = frame[6]
CRC-16/XMODEM(frame[0:N+2]), polynomial 1021, init 0, no reflection,
xorout 0, "123456789" → 31C3. Do not put extra zero bytes on the wire.
```

Both ends emit `F1`. Capture direction separately. N74 byte assembly
`0x39af4–0x39b5c` starts a `0x1000`-tick timeout on sync, computes total
from byte 1 and checks CRC. `0x3cec0` rechecks sync, total ≥9, exact length
and CRC (`0x3aa1c/44`), splits off the first payload byte and dispatches on
**command and page**. The inner dispatcher does not generally distinguish
query and set classes. **Do not treat type 01 as read-only.** In particular,
a supposed reason query with a power-on payload can trigger radio teardown.
Unknown pages generally return silently. Validate type, marker, lengths,
reserved fields and ranges explicitly in a replacement.

TX `0x3c5dc → 0x3cf6c` uses scheduled (`0x3c5b2`, fixed eight bytes),
queued (`0x3c5ca`, variable) and direct paths (`0x3c59e` fixed, `0x3ce14`
variable). For example, a direct ANT data page can arrive before a status
already scheduled; keep a short provisional binding while opening. `0x3c0a8`
sets up two 128-byte UART buffers. `0x3c6a0` builds five receive slots
(102-byte stride) and five transmit slots (202-byte stride), including
two-byte length prefixes. `0x3c658` services one queued TX then one RX.
`0x3cdc8` can drop an arrival if full. These are separate from the loader.
In **1.156**, `0x3cd70` (RX) and `0x3ce34` (TX) each accepted ten
entries, dropped the eleventh and drained the first ten in FIFO order
in emulation. Keep that depth separate from the 128-byte driver buffers.
Budget 11,520 bytes/s per direction; a 16-byte frame takes ~1.39 ms.
Use bounded queues, preserve control and release events, count drops, and
resynchronize after bad length, CRC or timeout. Never route damaged frames
to side-effecting handlers.

**Time base used below:** `0x3323c` passes the word at `0x41654` to
`0x36490`, which programs RTC1 PRESCALER=1 at peripheral offset `0x508`
(`0x200073b0` initially points to `0x40011000`). At 32,768 Hz this gives
**16,384 ticks/s**. `0x33210` masks differences to 24 bits. Thus `0x1000`
is nominally 250 ms, `0x4000` one second. Busy delays are different:
`0x3dc24/44/64/84` loop over a 64,000-count calibrated instruction sequence.
Below, `D(n)` denotes n iterations, likely about n ms at 64 MHz. All timings
are derived from code; measure before prescribing electrical timing margins.

### Inbound dispatch inventory for N74 1.142

This covers all branches found in `0x3cec0–0x3cf6a`, `0x3c524/34/50` and
their page selectors. Layouts are sufficient to build fixtures. A handler
being present does not mean stock invokes it in every configuration.
Normal R set requests use type `02`; the tables below list **cmd / page**.

| Cmd / page | Payload | Behaviour |
|---|---|---|
| `00/53` | `53 xx ss mm hh day month1 year1900` | Exactly 8 bytes. Set calendar; input month is **one-based**. §7 |
| `01/01` | `01 …` | `0x3c9ec` immediately returns. Learn identity from power-on, not an assumed query response. |
| `01/17` | `17 type numLo numHi trans action xx xx` | `0x3ca14`: action 0 open, 1 close, other ignored. §8 |
| `01/24` | `24 op echoLo echoHi …` | `01` mode query, `00` handoff. §3. Exclude handoff from runtime test clients. |
| `01/25` | `25 13 …` | Application diagnostic file exchange, `0x3cbdc`; details below. |
| `01/26` | `26 …` | Application diagnostic acknowledgment; `p[5]==0` clears the retained error record. **Not safe to probe.** |
| `01/F2` | `F2 16 op xx …` | BLE-side scan, link and profile operations `01/03/07`. §8 |
| `10/E1` | `E1 02 selector TL TH FF 00 00` | Exactly 8 bytes; scan duration LE16, 0 stop. `0x3c7e8`. §8 |
| `10/E2` | `E2 group …` | Groups `02`, `0B`, `0C` only. Queued handlers below. |
| ANT profile command | Eight profile bytes, including page number | `0B 11 22 23 28 78 79 7A 7B 7F 80` reach the bridge. A second mapping rejects `7F` for sending. §8 |

**Group `02`:** `E2 02 idLo idHi xx valueLo valueHi xx`. R normally fills
`xx` with 0. `0x3c82a` loads two LE16s; `0x395d4` dispatches the ID.
Most setters use only the low value byte. No generic class-5 success ACK
was found on this path. In particular there is no N22-style `E2 01` group
or page `01/18` handler here.

| ID | Value / effect | N74 code |
|---|---|---|
| `00` | 0 immediately requests output shutdown then posts event 4; 1 posts event 3 (power-on exchange); 2 ignored; 3 lowers P0.04 and posts event 5. | `0x392e0` |
| `02` | 0/1 low/high P0.10. Net unknown. | `0x391f0` |
| `03` | Calls P0.12, P0.11, then P0.15 setters. Value 2 pulses the latter two; P0.12 only handles 0/1. | `0x395ea,0x39604` |
| `07` | GNSS, full LE16. 0 lowers P0.13; 1 pulses P0.23 high then low; 2 cycles P0.13 low/high then pulses P0.23. | `0x39622,0x39418,0x39484` |
| `08` | 0 restarts two sensor timers at `0x148` ticks, emits F0 and sets a flag; 1 uses `0x333`, emits F0 and clears it. Flag also affects charge policy. | `0x39646,0x396fa,0x396b8,0x3c45c,0x3879c` |
| `09` | Panel/touch reset control P0.11: 0 low, 1 high, 2 pulse sequence. | `0x39672 → 0x3923c`; H C706 `mg_panel_axs1523_reset` |
| `FF` | P0.15 low/high/pulse. Physical function unverified. | `0x39604 → 0x393a6` |

**Group `0B` lighting:** `E2 0B effect R G B xx xx`. Bytes 3–5 form one
**big-endian** 24-bit colour (`0x3c84e → 0x38f68`). `01` breathe, `02` flash,
`03` on, `04` flow, `10` off. `11/12` store a colour in retained RAM
`0x2000ffa8` with CRC of the four-byte word; zero becomes `FFFFFFFF`
(disabled). No flash persistence demonstrated. `0x38ed8` defaults to
`1F78FF`, restores valid colour, and selects internal start effect `11` unless
disabled. The dispatcher treats incoming `11` differently from internal `11`.

**Group `0C`:** `E2 0C xx xx xx 00 rate xx`, rate `04/08`. `0x3c810 →
0x37608 → 0x374b0` sets ANT channel 4 period `1FF6/0FFB` (8182/4091 ticks,
~4/8 Hz). This sets the local receive period; it does not prove remote
reconfiguration.

### Outbound pages

Type `04` unless specified. Do not require a type `05` ACK to advance the
power handshake. Scheduling may change the order relative to direct sends.

| Cmd / page | Payload and interpretation | Producer |
|---|---|---|
| `10/E2` | `E2 02 00 00 FF reasonLo reasonHi FF`; state 3 emits **4** (charge screen), state 5 **6** (manual startup). N73 also accepts **5** as manual. | `0x388aa–c0,0x39590,0x3c884`; N73 `0x4206e0dc–fa` |
| `01/01` | `01 01 4A 00 6B 00 FF 00 2A 0B`. Page then 9-byte node object. | `0x419c0,0x3c9b4,0x3c9ee` |
| `01/27` | `27 addr[6] len name[len]`. SVC `6D` supplies address, `74_%d` uses low 16 bits of FICR DEVICEID[0]. Treat as identifying data. | `0x3ccf0–0x3cd68` |
| `01/24` | `24 01 echoLo echoHi 00 01 FF FF`, app mode. | `0x3cb1c,0x3cb84` |
| `10/49` | `49 keyLo keyHi FF FF FF eventLo eventHi`, subtract `8000` from LE16 event. | `0x38d34,0x3c994` |
| `00/52` | `52 FF FF FF mVlo mVhi percent FF`. Filtered voltage, integer percentage. | `0x38596–c8,0x3c764` |
| `10/F0` | `F0 02 raw FF FF FF FF FF`. Internal 2 becomes 0. | `0x387e0,0x3c8b4` |
| `00/53` | `53 FF sec min hour day month0 year1900`. Type `05` on first tick after accepted set, otherwise `04`. | `0x39a7e–a8,0x3c7c6` |
| `10/F1` | Variable-length measurements: `00,01,03,04,0A`, §7. | `0x396d6,0x3c8ce` |
| `10/F3`, `01/17`, profile cmd, `01/F2` | Radio discovery, status, data, BLE reports. | §8 |
| `01/25`, `01/26` | Diagnostic file metadata/data below. | `0x3cba4,0x3cc90` |

**Version:** N74 stores `01 00 4A 00 6B 00 FF 00 2A 0B 00 00` at
`0x419c0`; serializer drops alignment padding. OnelapFit
`ReadSRAPNodeBasicInfoDeviceInfoCommand.decodeRealData` supports `p[1]` bit
7 boot, low 7 address; `p[2:4]` node ID, `p[4:6]` manufacturer LE16, `p[6]`
configuration, `p[7]` hardware, `p[8:10]` secondary then primary. Thousandths
= `100*p[9]+p[8]` = 1142. H's displayed `0.42.11` is consistent with
R's decimal tuple of bytes 7–9. It does not independently identify this unit.

**Diagnostics:** application page `25` requires `p[1]=13`. If `p[14:16]`
are zero and the length after page is ≤20, it selects metadata, otherwise
the data branch (`0x3cbdc–0x3cc0e`). Metadata path `0x3cc14` checks high
nibble of `p[2]` for 1, includes size at reply `p[8:12]`, count 1 at
`p[12:14]`, CRC at `p[14:16]` and `nrf52_error_file` at `p[20:]`.
Data `26 01 00 lenLo lenHi text…` uses `0x3ccd0`. `0x3c490` formats
`r2:%d,%d,[…]` from retained fault words. `0x3ccc4 → 0x3c444` clears 64
bytes at `0x2000ffb0` on success. Keep diagnostics, loader traffic and normal
control in separate states. Never acknowledge an error record automatically.
In 1.156 the equivalent diagnostic selector is `0x3cb78`, formatter
`0x3c420`, clear path `0x3cc60 → 0x3c3d4`. With a synthetic fault record,
nonzero acknowledgment status preserved it; zero cleared it. The formatter
reads words 2 and 6 in decimal, then 5 through 14 in hex. See §3 for the
new meaning of word 6.

## 5. Boot, power states, GPIO and keys

### Execution model

N74 `0x36f6c–0x37016` masks RTC2 sources, starts/feeds the watchdog, restores
the retained clock, starts RTC1 and a scheduler (`0x3c40c`, arguments 20, 64,
buffer `0x2000bb90`), initializes power management, sets initial outputs,
starts BLE and ANT, installs the state table and keys, restores battery state,
and initializes temperature, lights, charge detection and the second tick.
After a UICR-dependent branch the main loop runs pending work / power management
`0x3c3e8`, UART `0x3c658`, TWI error service `0x39718`, and one ANT event
`0x37a6c`. Preserve the ability to wake and manage the battery with no ESP.
UART initialization is state-dependent, not guaranteed immediately after reset.

### Complete transition table in this build

This table is for 1.142. Apply [the three 1.156 rows](#n74-1156-differences)
for the owner's version, including state 6.

`0x38a88` sets initial state **1** and registers 25 records at `0x2000a40c`.
Each eight-byte row is `from, event, to, pad, Thumb callback LE32`.
`0x38ab4` schedules the event byte. `0x330d2` looks up the pair and
`0x38a64` calls the action **while still in the old state**. Only a nonzero
return commits the new state. Unlisted pairs have no table action. Pin
changes made before posting the event still take effect. State names are
inferred: 1 standby, 2 reset sequence, 3 external-power start, 4 reduced
power, 5 full run. IDs below are hex. Grouped rows share the indicated action.

| From | Event | To | Callback | Observable work |
|---|---|---|---|---|
| 1 | `02` | 5 | `3891C` | Recheck cell. Refuse if ≤5%; otherwise call full start. |
| 1 | `06,07,08` | 3 | `388E8` | Enable queues, UART, reduced start sequence, TWI mode 1. |
| 1,4 | `0E` | 5 | `38900` | Retained restart, full start. |
| 3 | `09` | 1 | `38834` | Clear queues, stop UART and run output shutdown. |
| 3 | `02` | 5 | `38900` | Full start including TWI mode 2 and startup lighting. |
| 3 | `08` | 3 | `38848` | Report F0. |
| 5 | `08,06,07,09` | 5 | `38848` | Report F0. |
| 3,5 | `03` | same | `3888E` | Host power-on exchange, reason 4 or 6 respectively. |
| 4 | `07,01` | 5 | `38964` | Queues, UART, full sensors, P0.04 high, P0.27 low, P0.18 pulse. |
| 5 | `04` | 1 | `3897C` | Common teardown `38990` after shutdown command. |
| 5 | `05` | 4 | `38986` | Same teardown after P0.04 low. |
| 1,4,3,5 | `0A` | 2 | `38852` | Reset preparation, lighting effect `21`. |
| 2 | `02` | 5 | `389E4` | Calendar save, D(5), AIRCR SYSRESETREQ; reset supersedes normal return. |
| 4 | `0F` | 1 | `38884` | Low battery shutdown. |

**Event sources:** `01` key callback while in state 4; `02` long A outside
states 4/5 or a separate service path; `03/04/05` power command values
1/0/3; `06` external power present at init or entering charge state 0;
`07` external power rising; `08` charge state 2; `09` falling or charge
state 1; `0A` key chord; `0E` retained magic; `0F` ≤5%. See `0x38b98`,
`0x392e0`, `0x39136`, `0x35980`, `0x3874c`, `0x38b44`, `0x3956a`,
`0x385cc`. The same event can have several causes.

**What the other end does:** N73 1.967 dispatches `E2 02` to queue type
8 with `p[2]` and `p[5]` (`0x42063457–5a,0x420634cd–fe`). The consumer
`0x42062bac–af → 0x42062d45–65` calls `ArmSendPowerOnSysEvent`.
`0x4206e0dc–fa` maps low byte **4 → event 2**, `SYS_EVENT_DEVICE_OFF_CHARGE`,
and **5 or 6 → event 1**, `SYS_EVENT_POWER_ON_MANUAL`; other values skip
the send. See string table `0x3fca4214`, consumers `0x4206e800–8ac`.
N74 1.142 emits 4 or 6 in this exchange. 4 was reported on a different C706 at
manual boot. A user action, the current nRF state and the ESP's selected
UI are three distinct observations. In particular a retained restart can
enter state 5. Never infer cable presence or a specific key from the reply.

**Power-on exchange:** `0x3888e` closes the mapped ANT set, stops discovery,
stops BLE scanning and closes active BLE links in the enabled configuration.
It issues reason, identity, clears the handoff marker, emits F0, invokes
both charger register-7 routines and queues page `27`. Repeating the exchange
can destroy active connections. R's safe policy is mode query once, wait
50 ms, request power-on and GNSS wake at about one-second intervals until
alive with backoff, then stop. Retain the 8 s ANT guard for interoperability;
the exact 5 s failure window described by H on C606 is unverified on C706.
An improved host should match a well-formed reason reply, time out safely
and avoid a power-on retry while recording an active radio session.
Stock N73 retries the type 2 request while waiting for a system event
(`0x4206e6a9–71f`). After more than 300 failed receives its
`SendCheckPowerOnReasonCmd` uses type 1 but **the same eight bytes**
(`0x4206e78d–7a2`, `0x4206d350,0x4206d3c0`, `+0x115dbc`).
The N74 replay below confirmed that both types repeat the exchange.

### GPIO inventory and ordering

All numbers here are **Nordic P0**, decimal. Direct pin observations use
output config `0x3df2e`, clear/set `0x3dfb8/0x3dff4` and input `0x3dfe4`.
The column on the right describes software associations. No continuity test,
voltage, idle current, pull-up rail or active level beyond the GPIO was measured.

| P0 | Code and observed operations | Association / confidence |
|---|---|---|
| 00,01 | No confirmed application GPIO role | Check LF clock source before assigning. |
| 02,03,14,20,25 | Read via `0x38be0` and GPIOTE setup `0x38c1c` | Five active-low keys, high. Mapping below. |
| 04 | `0x391a4`, high on full start, low on value 3 or shutdown | Full-mode rail or enable, medium; not uniquely identified as ESP EN. |
| 05,19 | `0x3952c` paired high then D(5), or paired low | Peripheral supplies/enables, medium. |
| 06 | `0x394ba` high then D(5), low on deinit | Peripheral supply/enable, medium. |
| 07,24 | `0x39284,0x391ca,0x39374` coordinated switching | Host/rail control candidates, medium. Separate functions unconfirmed. |
| 08,09 | RX, TX, §4 | UART, high. N74 startup conditionally clears UICR NFCPINS bit 0 and resets (`0x31980–da`), relevant to 09/10. Do not reproduce persistent writes on the owner's device. |
| 10 | `0x391f0`, on in both starts, off at shutdown | Shared enable, net unknown. |
| 11 | `0x3923c`, command 09 and grouped 03 | Display reset, high by H + code. Touch coupling unmeasured. |
| 12 | `0x39216`, high on both starts, lowered in reset | Power/reset candidate; do not assume polarity at ESP. |
| 13,23 | `0x39418,0x39484`, command 07 | GNSS rail and wake respectively, high functional confidence from H. |
| 15 | `0x393a6`, separate high/low/pulse control | Secondary reset-like line, medium. |
| 16,17 | TWIM SCL/SDA respectively, `0x3edc4–d4` | Sensor, light and charger bus, high. |
| 18 | `0x393ee` high, D(5), low | Reduced-power wake pulse, destination unknown. |
| 21 | No established application GPIO use | Check reset configuration; no evidence of a dedicated ESP-to-nRF reset. |
| 22 | `0x3944e` input with pull-up following P0.13 low and D(5) | GNSS-associated, low confidence on net. |
| 26 | Sampled at `0x386f4`; result overwritten on this path | Status candidate only. |
| 27 | `0x390c8(1)` drives low, `(0)` high | Charge permission, active-low inferred from temperature and USB policy. Safety critical. |
| 28,29 | SAADC input selectors 5 and 6 in the expanded config | AIN4 thermistor and AIN5 battery divider, high by Nordic pin mapping. |
| 30 | GPIOTE both-edge input `0x390fc,0x35980` | External power present when high, high functional confidence. |
| 31 | No confirmed role | Leave unassigned. |

**Sequences:** `H/L` mean GPIO level, not voltage at the controlled part.
`pulse(11/15)` = D(10), H, D(10), L, D(10), H. `pulse(23)` = H,
D(5), L. Actual rail rise and hold requirements remain unknown.

| Path | Order |
|---|---|
| Cold init `394E6` | L24, L5/L19, L6, L11, L12, L7, L4, L10, H27, D(105), L13, D(5), configure 22. |
| Full start `3930E` | H12, H10, H4, L27, H7, pulse 15, pulse 11, D(5), H13, pulse 23. Then full sensor init. |
| External-power start `39350` | H12, H10, L27, H7, pulse 11. Then minimal peripheral init. |
| GNSS value 2 | L13, D(100), H13, pulse 23. Value 1 only pulses 23. Preserve the ESP's Airoha parking protocol. |
| Command shutdown `392AA` | L11, L15, L12, L7, L4, L10, H27, L23. P0.13 is not explicitly cleared here. |
| Chord path `38852` | Clear queues, stop UART, call `3974C(0)`, L7/H24, L12, D(10), H7, select lighting 21. |

In 1.142 common teardown `0x38990` stops BLE, resets ANT event slots, stops UART,
disables key scanning, saves clock and filtered battery, clears queues,
closes channels and scans, schedules lighting off, rearms keys after `0x2000`
ticks and rechecks external power. In 1.156 key rearm is a stub and a
different timer completes the transition through state 6 (§1). Both
teardowns differ from the shorter
handoff teardown. On a bench measure ESP VDD and EN separately alongside
UART, panel reset and P0.04/07/12/18/24. Do not guess which single pin
keeps the host alive during a Nordic reset.

### Five-key interpreter

`0x412ec` contains five LE32 pin numbers, confirmed by the switch at
`0x38be0`. Index → printed role follows R/H, physical position unverified here.

| Index | Key | Pin | Host action examples |
|---:|---|---|---|
| 0 | A | 14 | Lap/back; long power |
| 1 | B | 25 | Bell/intercom |
| 2 | C | 20 | Start/pause/select |
| 3 | D | 3 | Next |
| 4 | E | 2 | Previous |

Interrupts initiate a one-shot scan rearmed every `0xA4` ticks (~10 ms,
`0x3c310/38`). Five consecutive changed samples settle a transition
(`0x31100`). Records `0x38ccc` and `0x38d74` contain parameters
`25,10,8,125` in scans. The state machine at `0x30df4–0x31036` starts
the count at 5 on a settled press. Model **1** click on release,
**4** held/repeat, **5** long release (possible even without a preceding 4).
Accept **2** as a possible double click. The branch at `0x30fe0–31004`
requires a count below 10 to enter the multi-click path. With five-sample
debounce and the extra release step the shortest clean press reached
11 in replay. Do not require event 2 for normal operation. Expect
approximately 1.25 s to the first hold and 250 ms repeats, subject to
debounce and scheduling. Measure actual hardware timings;
H's older ~0.5 s assumption is not a C706 timing measurement. `0x38b98`
forwards only these four codes, `0x38d34` only in states ≥3. Idle for
>100 scans resets the five remembered events (`0x38afc`).

**Reset chord:** `0x38b44` requires remembered events `[0,4,4,0,0]`.
Elapsed `(RTC_delta >> 4) & 0xffff` must exceed 3000 (~2.93 s after
recognition). Event `0A` transitions to state 2. A subsequent event `02`
can request a system reset. This is **B+C**, not evidence that all five
keys force loader entry. Exact user-visible timing and power effects are
untested. The [Magene C706 manual EN-260319](https://device.report/m/b53da9a485f6a24a60cf5cb1689386777578f71fe67068a0ef6fd060d0a2d1ac.pdf)
(printed pp. 2, 4–5, 36–37) describes holding both bottom keys for
**20 seconds** until a beep for forced restart. See §9 for the distinct
internal threshold. Neither the manual nor the application establishes a
hardware override when the nRF application cannot execute.

## 6. Power source, temperature and fuel gauge

**Safety boundary:** the following describes stock observations for modelling.
Before driving any charger, identify the populated IC, cell chemistry,
thermistor, divider, protection and current limits independently. A matching
I²C address alone is insufficient. Use simulated inputs and dummy loads for
development. Do not replay register values onto an unidentified board.

### Charging

`0x3974c` enables 5/19 and 6, starts TWI and checks the lighting controller
and **two charger candidates** even outside full sensor mode. Seven-bit
addresses `6B` and `1A` have parallel driver paths. `0x3b9bc` checks
`(reg0B & 18)==18`; `0x3bb3c` checks `reg0B & 08`. A returned all-ones
value does not identify hardware. The model should allow either, both or
neither to respond. Stock initialization traces (hex register:value):

```text
6B  3B8E2  00:19 01:1A 02:1C 03:21 04:78 05:8F 06:E6 07:40 0A:00 0C:35 0D:E4 0E:D3
1A  3BA82        01:1A 02:B2 03:AA 04:78 05:BF 06:E6 07:48 0A:00 0C:75 0D:01
```

During the power exchange `0x3b9a6/0x3bb26` attempt `07:44` and `07:4C`
respectively. `0x3ba04/0x3bb84` extract `(reg08 >> 3) & 3` with a success
flag. `0x386c8` tries `6B` first then `1A` on failure. `0x35980` posts edge
events; `0x39158` resets charge counters, requests P0.27 low and starts
one-second checks while power is present. `0x3918c` stops them and raises
27 when power disappears.

| Inputs | N74 state at `0x20007279` and report |
|---|---|
| No external power | 1 → event `09`, F0 raw 1 when reported. |
| Powered, charger field 1/2 | 0 → `06`, raw 0. |
| Powered, field 3 | Count consecutive samples, state 0 until >60, then state 2 → `08`; F0 translates 2 to 0. |
| Powered, field 0 or no successful read | State 0 if P0.27 is low and either no driver reported success or percentage ≥99; otherwise 1 (`0x38720–34`). |

**Cable and status events can arrive separately.** A falling P0.30 posts
`09` immediately. The report action reads the cached state, which is
refreshed by the separate charge check. A change to state 1 also posts
`09`, even if P0.30 is high. State 3 reacts to either `09` by shutting
down outputs. State 5 reports F0 and stays running. In both states the
low-battery event `0F` alone has no table action (§5). Keep protection
independent of the UI and account for possible host power loss (§11).

**Verified stock interpretation, high confidence.** N73 1.967 forwards
`F0 02 value` unchanged as queue type 3, then calculation message 20
decimal (`0x42063504–21`, `0x42062ca3–c9`). Diagnostics copy it to
`0x3ca9bcbc` and pass the word to `0x420a362c` (`0x420a1aac–b7`,
`0x420a2100–1c`). At `0x420a369a` zero selects `Chargeing` (literal at
`+0x24ee4`), nonzero `No Charge` (`+0x24ef0`). The normal UI shows its
charge icon only for zero (`0x420cc614`, `0x42131f70–ab`). Stock
`0x421d0344–6c4` uses percentage and charge state. Zero charge-state byte
suppresses warnings; nonzero enables staged checks for 10–19%, 6–9%,
and a power-off event for 1–5%, after repeated qualifying evaluations.
Gauge 0% has a separate log/return path. Do not transplant this policy.

F0 is emitted on state notifications, exchange and control 08. It cannot
distinguish charging from full. The stock code also allows raw 1 while
plugged in. [R's `external_power()`](../../src/c706/power.py#L251) accepts
a positive USB host indication, then treats any nonzero F0 as external
power. **On battery, raw 1 could suppress critical shutdown.** Simply
inverting the test would still lose information. Capture F0, voltage,
percentage, cable events and charging current together. Model USB data,
external supply, charging, full and unknown separately. Keep independent
low-voltage protection regardless of stale or ambiguous F0.
The same predicate affects idle shutdown and power-log filtering. Treat
old `ext` values with caution. Existing `status_f0_battery`, `status_f0_usb`
and `status_f0_charging` observations, if present in a private bring-up
summary, are useful cross-checks. None was acquired from the owner's unit.

At `0x3877c–98`, for ordinary finite temperatures, the unsigned bit tests
request disable outside [1,49] °C and enable strictly inside (2.5,47.5) °C.
They leave the previous output unchanged in between. The inner test is
`(bits(T) − 0x40200001) mod 2^32 < 0x021dffff`. These are inferred
software thresholds, not safe cell ratings. The control-08 flag also gates
an 8-bit counter when percentage >84; after >10 qualifying samples it
requests disable (`0x3879c–b8`). The counter is cleared on insertion, with
no reset here for a skipped sample. This supports an **inferred 85% limit**.
Do not depend on this as the sole charge cutoff.

### ADC and percentage

- Battery: `0x3af70/0x3af98` SAADC channel 5, config at `0x2000a2f1`.
  Eight signed samples, remove maximum and minimum, integer divide by six.
  `0x3aac4` converts counts with gain/reference/resolution from config;
  multiply volts by 4 and 1000. Initial single-ended settings imply nominal
  `mV ≈ counts × 3600 × 4 / 4096`. Check offset and divider on a spare.
- Thermistor: `0x3b5c0/0x3b5e0`, channel 4, config `0x2000a2cb`, five
  samples, discard extremes, truncate mean of three, convert to mV.
  `0x39958` calculates `100 * mV / (3150 − mV)`, with a special value
  2000 at equality. The 110 float32 entries at `0x4130c–0x414c0` start at
  −30 °C. Examples: 2197.86 at −30, 357.70 at 0, 127.13 at 20, 50.65
  at 40. Physical resistance units likely kΩ. Report `0A`
  truncates temperature **before** multiplying by 100.
- **Stock interpolation quirks:** clamp `R ≥ 2197.86` to −30 and
  `R ≤ 10.98` to 80. Otherwise scan `i=1..109` in order for the first
  `table[i] < R`. Return `i−31 + (R−table[i−1])/(table[i]−table[i−1])`.
  Index 109 corresponds to 79 by interpolation, despite the 80 clamp.
  Indices 102–105 read `14.13, 13.62, 14.13, 12.67` (rounded). The
  **increase** at 104 is in the binary (`0x414a8`: `85 EB 59 41 7B 14 62 41`).
  Reproduce the first-match scan in tests. Do not sort the table or assume
  a binary search is equivalent. Use independently characterized limits for
  a replacement. The word at `0x414c4` is already a timer pointer.
- Gauge: `0x3843c` applies load/charge correction in state 0 using 30 LE16
  entries at `0x41500`, indexed by `floor((mV−3000)/50)`, capped at 29,
  zero correction below 3000. Subtract the correction, initialize if needed,
  then apply the state-dependent filter at `0x336b8`. For ordinary values
  the following approximates its float32 operations. With corrected input
  `x` and previous estimate `v`, start with `d=x−v+1e−8`. Below 3284 mV
  clamp `d` to [−0.1,+0.2]; otherwise clamp to [−0.02,+0.1] and, in
  state 0 with `4116 < v < 4325`, raise `d` to at least +0.035. The high
  branch adds `d` at `0x33734` **and again** in the common path at
  `0x33778`; the low branch adds once. A further cap of +2.08 at ≤3131
  is above those step limits. Against the last output at `0x20007270`,
  prevent increases in state 1 if it was nonzero, and prevent decreases
  in other states. Avoid assuming a voltage step instantly changes percent.
- `0x384d2–0x38562` selects the largest index from 100 down through 1
  whose threshold is **strictly below** filtered mV. State 1 disallows
  increases after initialization; state 0 disallows decreases; state 2
  forces 100 and 4335 mV. The raw ≤3000 path sets an internal 1 and returns early
  before the normal public-state copy. `0x3857c`, called from the second
  tick, samples every second in states ≥3, otherwise every 60th tick.
  It reports `52` only in states ≥3. At ≤5% it posts `0F`; the full-start
  check `0x38644` independently rejects that level.
- The following offline extraction gives the exact calibration inputs for the
  reference model. Compare traces under steady state and transitions before
  replacing the stock filter. New firmware should handle missing ADC samples,
  implausible temperature, open thermistor and stale voltage explicitly.

```python
import struct

def calibration(app):
    c, t, n = {73756: (0x11500, 0x1153c, 0x1130c),
               73596: (0x11450, 0x1148c, 0x11258)}[len(app)]
    correction = struct.unpack_from("<30H", app, c)
    threshold = struct.unpack_from("<101H", app, t)
    ntc = struct.unpack_from("<110f", app, n)
    assert threshold[::25] == (3000, 3547, 3811, 4007, 4320)
    assert [i for i in range(1, len(ntc)) if ntc[i] >= ntc[i-1]] == [104]
    return correction, threshold, ntc
```

## 7. RTC, retained records, sensors and lighting

### Clock

`0x39abc` schedules `0x39a5c` once per second. Every 61 calls it checkpoints
the calendar. Each call services watchdog, thermistor, calendar and battery.
`0x3bfac` increments seconds **before** converting to civil fields, packs
weekday into high day bits internally, consumes a pending-set flag once,
and `0x3c7c6` masks day to five bits. Wire months are zero-based going out.
On input `0x3c784` masks day, **subtracts one** from the supplied month and
calls `0x3c024`; years below 124 and converted timestamps below `0x67eb7b2a`
(2025-04-01 05:35:38 UTC if Unix) are rejected. H/R interpret the clock
as UTC; the wire has no zone indicator. Guard ranges and leap days before
conversion. An accepted set can yield a `05` reply one second ahead, or
the pending flag can be consumed while reports are suppressed.

| Retained RAM | Meaning | Evidence |
|---|---|---|
| `2000FF00` | LE32 seconds + CRC16 over the word in next word. Save adds 2; load adds another 2 after CRC and strict lower-bound check. | `3BFF8,3BF6C` |
| `2000FF08` | 60-byte handoff record, §3. | `3C468,3C480` |
| `2000FF58` | Filtered mV ×1000 as u32 and CRC; restored into both filter values. | `38664,385E4` |
| `2000FFA8` (1.142), `2000FF60` (1.156) | Startup light colour and CRC. | `38F8E,38ED8` (1.142); `38F04,38E34` (1.156) |
| `2000FFB0` | 16 fault words, including reset information at `+14` hex. | `3C490,36FE6` |

Treat these as separate no-init RAM records, never guaranteed across loss
of cell power. Use versioned, validated storage in an independent design.
Only share a record format with a resident component whose ABI is known.

### TWI and sensor samples

`0x418bc` = `10 00 00 00 11 00 00 00 00 00 68 06 06 01 00 00`.
`0x3b248 → 0x3dd18 → 0x3ed50` assigns 16 to SCL, 17 to SDA, frequency
`0x06680000` (~400 kHz), IRQ priority 6. `0x3b1f0/0x3b208` wrap register
read/write. `0x3b280` sends an address byte then receives; error `8202`
marks the bus for recovery. Main loop `0x39718` checks the flag, calls
`0x39908`, waits D(5) and requests full initialization even if the prior
mode was different. `0x3974c(2)` turns on full
sensors. `0x39908` stops timers, shuts down drivers and lowers supplies.
No direct ESP access to this bus is established.

Addresses below are **7-bit hex**. Register sequences identify compatible
driver families; actual markings, presence and orientation require inspection.
`F1` lengths include page and subtype. Fields are LE unless explicitly stated.

| Address, device hypothesis | Probe and processing | Wire report and nominal schedule |
|---|---|---|
| `30` magnetometer, MMC3630-class | `3B3AC`: `2F==0A`, `07` bit 4. `3B4F0` reads two OTP bytes at `2A`, reverses the halfword; `3B578` writes `20` then `08` to reg `08`. `3B474`: trigger `08:01`, poll `07` bit 0, read six bytes from 0. Refresh on counter 255, reject first halfword `FFFF`. | `F1 00 X16 Y16 Z16 otp[2]`, **10 bytes**, `3C8F8` serializes OTP high byte first, thus restoring bus byte order. `39838`, 20 Hz or 50 Hz. Preserve raw unsigned axes. |
| `13` three-axis accelerometer | `3B7FC`: `00==90`; `3B684` resets `36:B6,00`, polls `11:84`, configures `33:08`, `4A:20`, `50:51`, `56:01`, `0F:04`, `11:84`, `20:05`, `5F:80,00`. `3B830` reads six bytes at `01`, sign extends each LE16 then arithmetic shifts right two. | `F1 01 Xs16 Ys16 Zs16`, **8 bytes**, `3987C`, 20 Hz or 50 Hz. Signed 14-bit numeric range after shift; calibrate scale and axis signs with ±1 g poses. |
| `76` DPS/SPL-style pressure and temperature | `3BEA4`: `0D==10/11` selects `(3,16,32)` or `(3,32,8)` parameters to `368F0`; coefficients via `36628`, then `08:07`. `3BC04`: signed 24-bit big-endian pressure at 0 and temperature at 3. `367AC,36880` compensate; subtract 3 °C, maintain five pressure samples, drop extrema, filter at `31228`. | `F1 03 temp:s16 pressure:LE32`, **8 bytes**. Both multiplied by 100 then truncated at `398C0`; °C and Pa inferred with H/R. `0x666` ticks ≈10 Hz. |
| `29` dual-channel ambient light | `3B19C`: `(reg12 & 70)==70`; register numbers OR `80`. `3B004` writes `80:0B`, reads `14–17` as two LE16 channels, applies ratio curve. | `F1 04 light:u32`, **6 bytes**, `39680` multiplies by 11 then unsigned conversion. `0x6B8` ticks ≈9.52 Hz. Units need calibration. |
| SAADC 4, thermistor | §6, independent of the pressure sensor. | `F1 0A temp:s16`, **4 bytes**, centidegrees in whole-degree steps every second while state ≥3. |

No `F1 02` producer or serializer was found. Gyroscope support and fixed
5 Hz bundles in the simulator come from comparison assumptions. Failed
reads can suppress individual frames. Full mode starts two axis timers at
`0x333` ticks and `E2 02 08` changes them to `0x148` or back independently
of the other sensors (`0x397e2–0x3980e`, `0x396b8–0x39714`). At high rate
the axes alone cost ~1,700 UART bytes/s. Keep sample freshness per subtype.

**Magnetometer setup:** after identification, `0x3b4f0` uses `0F:E1`,
`12:11`, `13:80`, `0A:80`, reads two bytes from `2A`, then clears `0A`.
`0x3b3fc–468` clears `0A` again, writes `0F:E1`, masks register `20`
with `E7`, runs `0x3b578` (`08:20`, D(1), `08:08`, D(1)), then `09:00`.
The sample routine retries readiness with D(1) intervals; exhaustion
suppresses a sample. Treat OTP and board alignment as per-device inputs.

**Pressure compensation:** the following reconstruction uses conventional
coefficient names for the offsets accessed at `0x36628–0x368dc`. Treat
the registers as a big-endian bitstream, sign-extend **each** coefficient.

| Registers | Fields in order, width in bits |
|---|---|
| `10–12` | `c0:12, c1:12` |
| `13–17` | `c00:20, c10:20` |
| `18–21` | `c01, c11, c20, c21, c30`, each 16 |
| `22–24` for ID `11` only | Two 12-bit fields; first used below as `c31`, second stored but no use in `0x367ac` found. |

`0x368f0` programs both channels. For ID `10`, pressure config `06:45`,
temperature `07:C5`, shift bits `0C` set in `09`, common scale `0x7e000`.
For ID `11`, `06:53`, `07:53`, clear those shift bits, scale `0x780000`.
Register 07 is made from the readback of 06. With `p=rawP/scale`,
`t=rawT/scale` and `c31=0` for ID `10`, the arithmetic is:

```text
temperature = 0.5*c0 + c1*t - 3
pressure = c00 + p*(c10 + p*(c20 + p*c30)) + t*c01
           + t*p*(c11 + p*(c21 + p*c31))
```

Use float32 for the sensor calculations. The pressure history starts
with sentinel values. After five valid samples take the mean of the
middle three. The first such mean seeds a baseline `b` without emitting
a report. `0x31228` operates on three baseline-relative inputs and two
past deviations in double precision. For a filled history, `x` is the
trimmed mean minus `b`, `y` is the filtered deviation:

```text
y[n] = 0.0013487119*(x[n-2] + x[n]) + 0.002697423*x[n-1]
       - 0.8988589*y[n-2] + 1.893464*y[n-1]
wire pressure = trunc(100 * float32(b + y[n]))
```

Constants at `0x3141c–34`; verify the first two outputs separately since
startup fills unused input slots in order. Temperatures outside −40…85
reset the five-sample window (`0x3bd36–5c`). The separate altitude
calculation at `0x3bd68` uses 1013.25 hPa and 44330 m, supporting Pa as
the compensated pressure unit. The `F1 03` serializer sends no altitude.

**Ambient light:** use `a=ch0`, `r=ch1/a`, return zero for `a=0` or
`r≥2.13`. The visible `k*a−j*ch1` coefficients at `0x3b0ac–116` are
`(1.29,2.733)` below .26, `(.795,.859)` below .55, `(.510,.345)` below
1.09, `(.276,.130)` below 2.13. The next operations multiply by 102.6
then divide by double 102.5696 before the final ×11. Compare thresholds, rounding
and saturation against captures before asserting lux parity.

### Six-position lighting

TWI `20`, read `70` at `0x3ad24`, initialize effects and read `5B–5D`.
`0x3ae00` writes `58:66` and three bytes to `46+3i`, `47+3i`, `48+3i`
in **G,B,R** order for logical index `i=0..5`. Confirm colours electrically.
`0x38ae0` installs nine expanded records at `0x20007280`, stride 24:
name pointer, flags and ID at byte 6, repeat count at +8, interval ms at
`+12`, action and completion callbacks at +16/+20. `0x3c210` ignores an
already-selected effect; `0x3c26c` handles the countdown, callback and
queued next choice. `FFFFFFFF` denotes indefinite. A finite count of 2
means one action when the count is 2, then completion one interval later
when it reaches 1 and decrements to zero. The interval is clamped to at
least 5 ms. The controller's own PWM can have different timing.

| Effect hex | Count / ms | Action |
|---|---|---|
| `01,02,03` | 2 / 50 | Breathe `38E44`, flash `38E58`, on `38F38`; presets `A571,0203` for first two. |
| `04` | indefinite / 100 | Flow `38E6C`; completion clears via `38F18`. |
| `10` | 2 / 10 | All dark `38F18`, no peripheral teardown. |
| `11,12` | 2 / 15000, 12 / 100 | Internal start/end `38F54`, preset `7371`; completion clears / deinitializes respectively. |
| `20` | 2 / 10 | Clear, completion deinitializes peripherals. |
| `21` | indefinite / 1000 | `38E28`, all six red during reset sequence. |

The 36-step flow at `0x38e6c` uses the bytes at `0x20007228`. Light indices
`04 03 00 01 05 02`, clear in reverse order, light in reverse order, clear
in forward order. Then light pairs `42 42 35 35 01 01` and clear pairs
`01 01 35 35 42 42` (high nibble first), wrapping at 36. Physical ordering
is unverified.

## 8. Radio subsystem

### ANT channel plan

**1.156 compatibility:** all initial channel records below are unchanged,
including the two scan records at `0x41940/4c`. Pool `0x2000a960` still
has size `0x5a8`; the ten event slots moved to `0x2000dbe4`, metadata
`0x2000dbb8`. Open dispatch `0x37718`, map `0x32e4c`, close `0x37a00`,
TX `0x37ed0`, event dispatch `0x37a60`, status `0x377c2 → 0x3c9cc`.
Numbers in the table's open column refer to 1.142.

`0x37ca4` creates ten 48-byte event slots at `0x2000d57c` with metadata
at `0x2000d550`. `0x37fa8/0x37f64` enqueue/dequeue; `0x37a6c` drains
one event per loop. `0x3e354` supplies `0D 00 20 00 30 A9 00 20 A8 05
00 00` to SVC `FA`: consistent with 13 channels, pool `0x2000a930`,
size `0x5a8`. Two network setup paths at `0x37cde–f8`. A replacement needs
its own properly licensed stack and network access. No radio keys are
included here.

`0x32e1c` decodes the following 12-byte channel config: `+0 channel,
+1 channel type, +2 extended assignment, +3 RF, +4 transmission type,
+5 device type, +6 number LE16, +8 period LE16, +10 network`. It invokes
SVC `C2,D3,CD,D1`. The following is the **initial** table reconstructed
from §1 RAM, cross-checked against `0x376b8`. RF offset `39` hex (2457 MHz)
throughout. Nominal period units 1/32768 s. Profile names are inferred from
ANT device types and H; an open function does not prove every peripheral works.

| Channel | UART type hex | Initial device type | Period | Network | Config RAM | Open handler | Likely profile |
|---:|---|---|---:|---:|---|---|---|
| 0 | scan | `00` | 0 | 0 | flash `419F0` | `38098` | Wildcard / filtered discovery |
| 1 | `23` | `23` | 4084 | 0 | `2000A3CE` | `37DFC` | Cycling light |
| 2 | `28` | `28` | 4084 | 0 | `2000A384` | `37ED8` | Radar |
| 3 | `78` | `78` | 16140 | 0 | `2000A3BE` | `37B84` | Heart rate; verify unusual period on air |
| 4 | `0B` | `0B` | 8182 | 0 | `2000A3EC` | `374F4` | Bicycle power, selectable period |
| 5 | `11` | `11` | 8192 | 0 | `2000A3B0` | `37AB8` | FE-C trainer |
| 6 | `7B` | `7B` | 8118 | 0 | `2000A35A` | `3764C` | Speed |
| 7 | `7A` | `7A` | 8102 | 0 | `2000A376` | `37364` | Cadence |
| 8 | `79` | `79` | 8086 | 0 | `2000A368` | `37424` | Combined speed/cadence |
| 9 | `80` | `01` | 8198 | 1 | `2000A394` | `37908` | Di2-style; open sets type `80`, RX normalizes `01` to `80` |
| 10 | `22` | `22` | 8192 | 0 | `2000A3A2` | `382C8` | Shifting, including AXS |
| 11 | scan | `00` | 0 | 1 | flash `419FC` | `38098` | Second discovery channel |
| 12 | `7F` | `7F` | 16384 | 0 | `2000A3DC` | `377B4` | Special profile; exact product unresolved |

**Host interactions:**

1. After the startup guard, `01/17` open selects a channel by type. N74
   reads number and transmission type but **does not pass bytes 6–7** to
   `0x376b8`. R's `19 00` suffix is compatible padding for this parser;
   it does not establish a 25 s timeout. Open routines inspect SVC `E7` low
   two bits, initialize as needed, set ID (`D3`) and open. Preserve profile
   differences and avoid repeated open on a live channel.
2. Status `17 type numLo numHi trans status FF FF` at `0x37762 → 0x3ca30`.
   The high number byte is real. Examples `0x37568`, `0x3784c`, `0x37c1c`,
   `0x37d40`, `0x38360`: radio event `80` first announces 3 then forwards
   data. `08` (RX fail, return to search) reports 4; `07` (channel closed)
   unassigns and reports 5 in **1.142**. In **1.156**, `07` still
   unassigns via SVC `C3` but now reports **4**, just like `08` (e.g.
   `0x37ce6–fa`). Replayed all three events on all eleven non-scan
   channels in both applications with mocked ANT services. **Do not wait
   for 5 or interpret 4 alone as proof the channel was closed.** Track
   requested closure, sample age and a bounded search deadline separately.
   Suppress reopen on an intentional close; apply backoff on loss.
   An open request while already tracking can emit 3 with the requested
   identifiers (`0x37394–ba`, `0x37bc0–e4`, `0x38304–28`). Do not infer
   a fresh sample from it. H's periodic 5 s duplicate status behaviour is
   unconfirmed here. Keep R's stale-data check before reopening and distinguish
   requested closure from an unexpected drop.
3. Data: `type 04, cmd=device type, p=8 raw ANT bytes` via `0x3c59e`.
   No device number in these frames. Maintain one live binding per command,
   expire it on teardown, preserve toggle bit and unknown pages. Power,
   gearing, HR, radar and trainer semantics belong on the ESP. Never silently
   merge two same-type sensors or derive a full identity from a low byte.
4. TX: `0x37e70` requires seven bytes after the first page byte, rejoins
   all eight at `0x2000a34d` and invokes SVC `C8`. The command selects the
   channel through `0x32e58`; sentinel 13 drops unsupported types. No
   generic success ACK from this function. Keep remote-control traffic
   opt-in and out of passive capture tests.
5. Close `0x379a0` uses the same map. Device type zero closes
   `4,5,10,2,3,8,7,6,9,1,11,0`. **Channel 12 is exceptional.** `7F`
   can open and has an event routine `0x32ed0`, but generic send/close
   resolves it to sentinel 13 and the 1.142 dispatcher `0x37a00` handles
   0–11. **Independent RX confirmed in emulation:** the second observer
   (`0x41c70` in 1.142; `0x41bc0 → 0x32ec4` in 1.156) receives events
   directly. Injecting channel 12 event `80` via SVC `C1` produced status
   3 then a type-04 `7F` command with the eight supplied data bytes.
   Generic TX/close still excludes it. Physical accessory untested.

### Stock application fit for the ESP project

[ant_bridge156.py](ant_bridge156.py) uses the §3 emulator with the project's
own framing and decoders. From the repository root, with Unicorn 2.1.4:

```sh
PYTHONPATH=src python -B docs/research/ant_bridge156.py /path/to/N74_V1.156_A.payload
```

**Offline result, 2026-12-28:** for every key of `ant.LABELS` (channels
1–10), varied the first byte from `00` through `FF` with trailing bytes
`01 02 03 04 05 06 07`. All **2,560** synthetic receive events at
`0x37a60` produced the original eight bytes in `FrameParser`. The same
**2,560** ESP-built requests through the byte parser reached SVC `C8` with
the expected channel and unchanged bytes. In this schedule the first
data frame preceded status 3 on every channel. The test bypasses actual
pairing, injects event `80` with message ID `4E`, mocks channel identity
and drains between inputs. It cannot establish on-air delivery, radio
capacity under load, peer acceptance or loss rates.

| Need | Stock evidence and remaining test |
|---|---|
| AXS shifting, buttons, component batteries | Channel 10 passes page `02`, including repeated events, and the ESP's page-70 request for `52` reaches the radio call. Two synthetic event counters followed by a repeat produced one Function 2 press in `AntManager`. Verify the actual button encoding and battery replies on the bike. |
| Quarq | Channel 4 accepts the existing manual zero and both auto-zero request payloads. A synthetic `01 AC … FE FF` reply decoded as success with signed offset −2. Require a fresh answer from the intended meter; the call alone cannot confirm zero or change of auto-zero mode. |
| HR, speed, cadence, combined speed/cadence, Di2, radar | Channels 3, 6, 7, 8, 9 and 2 pass raw pages. Check pairing and reconnect with full IDs, HR reception, stale data and real radar target layout. Do not rely on the radar display for safety during validation. |
| Lights and FE-C | Channels 1 and 5 have a transport. ESP `Light` and `Trainer` currently decode only common pages. Test each required control exchange, profile role and feedback before promising control. |
| Phone and BLE sensors | The ESP already implements these roles (§8, [BLE design](../design/ble.md)). This avoids depending on which Nordic BLE configuration shipped. Measure coexistence and power cost. |

**What would justify replacement?** A required new ANT device type or
channel role outside the fixed mapping, reliable simultaneous attribution
of multiple same-type ANT sensors, or a demonstrated radio limitation that
cannot be addressed on the ESP or with a second sensor over BLE. First fix
the ESP assumptions in §9. Validate the bike with passive captures of known
actions, then test individually requested operations separately. Reproduce
loss and reconnect while recording, with BLE active, before a ride test.

### ANT discovery

`10/E1` duration zero stops. The path at `0x38098` checks status
of channels 11 and 0, enables extended metadata, clamps duration to at least
5, calculates `min(254, floor((T+1.25)/2.5)+5)` for the radio timeout
and schedules a software stop at approximately `T+1` seconds. Selector
`00` wildcard, `80` secondary network, `22` special shifting case, otherwise
filtered device type (`0x38140–ac`). In scan state 3 a timeout on one discovery
channel can open the other (`0x37a40`).

`0x3802c` requires metadata bit 7, extracts number/type/transmission/RSSI,
maps type `01` to `80`, skips number zero and transmission type 6. Report
is **eight** bytes `F3 03 type numLo numHi trans rssi 01`, RSSI signed
by H/R. `0x3823c` closes both and emits a terminal F3. The template at
`0x419d0` supplies a zero data pointer to the same serializer `0x3c96e`,
which normally sets flag 1. Do not infer that every end marker is eight
zero-padded bytes ending in 0. Capture the actual terminal payload; give
scans a host deadline, validate identifiers and accept known flag-0
terminators. No reliable list persists across a host power-on exchange.

### BLE paths and `01/F2`

**Observed configuration split:** `0x3e406`, `0x3a1be–0x3a22a` and
`0x36ff0` read UICR CUSTOMER[0] at `0x10001080`. Equality to `A5A5A5A5`
selects the multi-link path. The other branch installs a different service
and advertising. The physical value has not been read. Do not program UICR
to choose a mode. `0x36b7c` sets `74_%d` from the device ID. Stack
configuration includes MTU 247 and attribute table size `0x580`.

- **Multi-link branch:** `0x3a85c` sets up scanning and six 42-byte slots
  at `0x2000cd50`, initially handle `FFFF`. Slot fields: handle LE16,
  profile byte, six address bytes, name length, name storage. Ten temporary
  discovery slots at `0x2000cbac`. `0x3a53c` considers advertisement events
  0/3, deduplicates addresses, parses names and profiles, and emits an F2
  discovery report when both are present. `0x3a8dc` matches by name/address
  and can issue connect SVC `8C`. `0x3a668` stops pending attempts and
  disconnects/clears six slots. Exact pairing/security policy unverified.
- **Services:** initialization `0x3a1f4–220` references vendor UUIDs `DC01`
  (`35598`), `CC01` (`35160`), Battery `180F` (`33F42`), Device Information
  `180A` (`34602`), Heart Rate `180D` (`34D38`), Cycling Power `1818`
  (`342C0`), `FFF0` (`348FC`) and `BE80` (`34EBC`). Some are short IDs
  on vendor bases. These are service registrations, not a complete list
  of supported accessories or proof of a BLE update service.
- **Alternate branch:** `0x3a428 → 0x35394` sets up `CC01`, installs a
  callback via `0x39000 → 0x3a418`, and starts advertising `0x39be8`.
  `0x3904c`, `0x371c4` and `0x3723c` handle a separate `5A` command family
  with subcodes 0–3 associated with rail operations and event 2. Its purpose
  may be factory service. It is separate from the ESP A5 UART. Do not expose
  hardware control over an unqualified replacement BLE service.

**Alternate service replay, both versions.** Running `0x35394` (1.142)
or `0x353f0` (1.156) with successful mock SVCs `62/A8/AA` produced the
same registration requests. The §3 vendor base is at `0x41948/0x41898`.
`CC01` is primary. `CC02` and `CC03` request properties `1C` (write without
response, write, notify), initial length 0. `CC04` requests `02` (read),
initial length 4 with the literal ASCII `0x50`. All three request maximum
length 244. No `CC05/06` registrations occurred in this routine. This
describes the parameters passed to the stack, not a live GATT discovery
or evidence that this branch runs on the owner's unit.

`01/F2` handler `0x3ca4e` requires `p[1]=16`, operations below. `p[3]` is
skipped. Preserve unknown bytes in offline traces. Do not assume that an
address is sufficient to match a private BLE identity.

| Operation | Data from `p[4]` | Implementation evidence |
|---|---|---|
| `01` | selector byte, LE16 enable/duration | `3A9D0`: cancel pending scan/timer. Zero clears flag; nonzero, when enabled, tears down links and arms a **fixed `0x50000`** tick delay (~20 s). `3A6B0` stops ANT discovery, selects filters and starts scan with field 1000. |
| `03` | address[6], LE16 time, profile, name length, name | `39E38,3D08C,3D0F4`: find by name, zero time requests disconnect/removal; nonzero can return existing status or queue discovery/connection. New scan parameter is low 16 bits of `(time−5)×100`; reject invalid values in a replacement. |
| `07` | profile, 8 header bytes, `p[13]` length, `p[14:]` data | `3A4B4`: `05 → 39F58` (cycling power), `07/08 → 3A354` (CC01), `14 → 3A0F4` (FFF0), `15 → 3A2FC` (BE80). Require a live matching handle and validated data length. Header semantics unresolved. |

The four BLE writers enforce a 244-byte ceiling (`0x34372`, `0x352ee`,
`0x34a32`, `0x34ffe`). The UART receive slots are smaller. For a 100-byte
frame budget, subtract 8 for framing and 14 for the prefix, leaving **78**
data bytes. This is a conservative model limit, not a measured peer maximum.
Reject mismatched lengths before touching a radio. Discovery filters include
the strings `QED`, `PES`, `L308_`, `P7` (`0x3a73e–78`, literals `0x3a848`)
and UUID records `BE80`, `FFF0`, `180D`, `0000` at `0x2000a326`. Exact
name matching rules and the meaning of the zero record need confirmation.

**Discovery classification:** `0x3a5ce–606` extracts a complete local name
(AD `09`, fallback `08`), then applies manufacturer, service UUID and
appearance tests in this order. Later matching assignments can overwrite
earlier ones. In this table `m` starts **after** AD type `FF` and words
are LE16. Check lengths before matching any field.

| Matcher | Condition (hex) | F2 profile |
|---|---|---|
| `31498` | `word(m,0)=08AA`, `m[4]=FA`, `m[2]` is `14` or `15` | `14` for either |
| `31498` | `word(m,0)=FFFF`, `word(m,3)=006B`, `word(m,5)=011C` | `08` |
| `31498` | As above, last word `012A` or `0161` | `07` |
| `31498` | `word(m,0)=FFFF`, `word(m,2)=006B`, `word(m,7)=001F` or `014C` | `05` |
| `31578` | Service `180D` / `BE80` in filter list | `04` / `15` respectively |
| `3143C → 33822` | AD `19` appearance `0340` or `0341` | `04` |

**1.156 overrides, tested with synthetic advertisements:** at `0x31488`,
`08AA` with `m[4]=FA` now also accepts `m[2]=17` as profile `14`.
For `FFFF` with `word(m,3)=006B`, `word(m,5)=011C` still wins as `08`;
otherwise `07` requires `m[2] >> 4 == 2` and `m[7]=22`. The former
`012A/0161` matches alone no longer suffice. Six 42-byte links now start
at `0x2000cda0`. Discovery `0x3a498`, connect `0x3a838`, F2 parser
`0x3c9ea`, serializer `0x3ca20`. No evidence of a new recovery service.

The UUID classifier also has a branch for `1816` and the appearance
classifier has other cases. Their initial lists omit those values. A
registered service, a scan match and an available write route are three
different capabilities.

`0x3a00c → 0x3ca84` serializes `F2 16 event FF profile addr[6] nameLen
name… tail…`. Event `02` discovery appends one byte (likely RSSI),
`04` link status appends one byte (`02` existing, `03` disconnect paths);
`05` profile data appends `kind len bytes…`. Missing detail pointer uses
`FF`. Relevant callers `0x3a640,0x39f22,0x39fea,0x39c44`. Keep raw profile
data until characteristic-specific captures establish commands, acknowledgments
and retry semantics. No evidence here of an nRF BLE rescue loader.

## 9. Reimplementation and validation

### Proposed architecture for the implementing agent

Use three independently testable targets: a host-side reference model,
a standalone nRF52832 application on a recoverable bench board, and the
existing ESP application talking to the model or a stock companion. These
are research recommendations. No production linker layout, replacement
loader, protocol extension or project contract has been adopted.

**Nordic components and ownership**

| Component | Inputs and outputs | Failure contract |
|---|---|---|
| Startup and board support | Capture reset flags, retained records, WDT state and board identity. Provide monotonic ticks, timer compare, GPIO sampling, DMA, TWI and ADC behind the same interfaces used by the model. | Refuse an unsupported board. Keep charger and loads isolated on the bench. Never derive a GPIO default from a guessed net name. |
| Power controller | Sole writer of rail, reset and charge-permission outputs. Consume ordered events `(tick, source, event, value)`; expose state, pending action and reason. Use §5 as the reference transition function. | Validate actions in the old state. Serialize multi-step pin changes with deadlines; recheck safety before each enable. Abort pending starts on a conflicting shutdown. |
| Battery and thermal monitor | Sample cable, cell, thermistor, charger status and validity independently. Publish one timestamped snapshot; request inhibition through the power controller. | An invalid or stale safety sample must prevent charging on the bench. Never let an ESP request or a sensor-rate change override inhibition. Qualify independent hardware protection. |
| Input, RTC and lighting | Scan debounced pins; keep local recovery input independent of ESP traffic. Schedule by monotonic time. Convert civil time at the wire boundary. Render lighting from state changes. | A clock correction cannot move a deadline. A broken light or sensor transaction cannot stall key or power processing. |
| UART and page codec | DMA/interrupt completion posts buffer descriptors. One worker enforces §4 length, CRC, command, page, role and state before dispatch. Serialize from immutable snapshots. | Reserve queue space for power, replies and key release. Coalesce old periodic samples, count drops and expire partial frames. Exclude update and destructive diagnostic actions from the runtime build. |
| Sensor bus | One owner arbitrates charger, sensor and lighting jobs. Store raw readings, unit conversions, calibration validity and sample age separately. | Give charger checks priority. Bound bus waits and retries; isolate failed sensors and mark data unavailable. Never substitute a synthetic gyro or last good temperature for a fresh measurement. |
| ANT and BLE adapters | Stack events become bounded descriptors. Track channel, complete identity, connection generation and pending operation. Separate discovery, binding and profile decoding. | Reject stale events after close, cancel or reset. Radio initialization or loss of the host must leave local safety and keys operational. |
| Supervisor | Track completed work and deadlines for each required service in the current state. Own normal WDT reloads and capture a bounded fault record. | A timer interrupt, UART polling loop, or idle radio callback alone cannot qualify as progress. Check service opportunities even during intentional inactivity. |

**Bring-up order.** First validate the memory map at link time against
the chosen bench stack, RAM negotiation and boot reservation. Assert that
vectors, initialized data, zeroing, stack, DMA pools and retained records
cannot overlap. The §1 addresses describe one vendor build. Do not use
`0x4201c` as an inferred slot limit. At entry apply §3's watchdog and
retention rules, then establish safe outputs, timebase, input sensing,
charge inhibition and a working event loop before enabling any optional
peripheral. Reproduce stock event order in the model. On the bench, start
with disconnected outputs and radios disabled. Add the UART, then sensors,
then each radio independently. Measure high-water RAM and stack use with
all supported links open.

At each wake handle urgent safety work, timer expirations and a bounded
share of UART, bus and radio completions, then evaluate progress and sleep
until the next deadline or interrupt. Use wrap-safe tick differences
within a half-range, or extend the hardware counter. Keep the main loop
responsive during delayed rail steps. An absent ESP is a valid operating
condition. A wedged power worker is a fault. Distinguish them explicitly.

**ESP integration order.** Keep the [existing HAL](../design/architecture.md)
and its single UART reader. Implement and test these changes in order:

1. Separate raw F0, its receive timestamp, USB host detection, charge
   indication and confirmed supply. Protect ride saving and shutdown on
   sustained low voltage, including stale telemetry. Recheck [power policy
   assumptions](../design/power.md) and log interpretation together.
2. Model link phases `unknown → application seen → reason received →
   radio guard → ready`. Accept a valid reason even if the mode reply
   was lost. Handle identity and F0 independently, in either order. A
   loader indication suspends application traffic and raises a diagnostic.
   Silence expires freshness; avoid automatic update or disruptive
   re-handshake on a late sensor packet. Invalidate pending operations
   on a confirmed peer restart.
3. Apply the per-page changes below to the simulator and parser together.
   Keep raw captures private. Route only validated, timestamped samples to
   telemetry. Test key releases across task restart and ANT rebinding after
   host-only reset. The [ESP task watchdog](../decisions/261228-104225-28-task-supervision-and-watchdog.md)
   observes ESP progress; it cannot prove Nordic health or enforce rollback.
4. Keep any future installer separate from both runtime parsers. On a
   recoverable test system require an authenticated, board-matched image,
   preflight power checks, independent entry, a verified restore source
   available without the failing application, durable install state and
   a bounded trial. Confirm only after sustained power supervision, local
   input and a bidirectional compatibility check. Inject failures before
   and after every persistent transition. Apply all §3 release criteria
   independently to the actual target.

### Changes needed in the existing model

This report is a specification. It changes no firmware, simulator or backup
tool behaviour. Keep the existing C606-derived behaviour as a separate
test fixture where useful. The C706-specific deltas are:

| File | Current assumption | C706 target |
|---|---|---|
| [nrf.py](../../src/c706/devices/nrf.py) `handle_frame` | Any sufficiently long `E2 02` makes the link alive; `fw` is a three-byte tuple. | Validate matching reason and report node, manufacturer, raw HW/FW, boot flag and formatted version separately. Keep app limit separate from update trace limit. |
| `nrf.py` `_sensor` | Common minimum eight bytes; `00` stores six bytes as OTP; assumes gyro and ±8 g / 32768. | Validate by subtype. Split XYZ and OTP; allow 6/4-byte light and NTC frames. Keep raw acceleration until scale is calibrated. Mark missing gyro unavailable. |
| `nrf.py` `_rtc`, key input | Parses zero-based reports, reads only key and event low bytes. | Retain report convention. Validate set month separately, handle one-shot type 05, support double-click 2 and repeated 4. Avoid duplicate host long-press triggers. |
| [ant.py](../../src/c706/devices/ant.py) `_status`, `_scan_result` | Binds unpaired status with `p[2]` only, scan ends on flag 0, reopens on 5. | Combine `p[2] \| p[3]<<8`, retain transmission type, handle terminal uncertainty and timeout. Test status 4 after both close and tracking loss in 1.156, with stale-data and intentional-close guards. |
| [power.py](../../src/c706/power.py) `external_power`, `_battery` | Positive `usb_host()` or nonzero F0 suppresses critical-battery handling. | Raw 1 means no charge; neither value proves cable presence (§6). Test low voltage with raw 0, 1, missing and stale F0, including a charger without a USB host. |
| [nrf_emu.py](../../sim/nrf_emu.py) | Synthetic ACK, reason 4, zeroed identity, F0=0 on battery, RTC 5 Hz, battery every 300 ms, bundled 5 Hz sensors, zero-padded events and first-handshake-only teardown. | Add separate state 3/5 fixtures, real identity/mode type and padding, second tick, two rate settings, charger transition fixtures and repeated exchange teardown. Do not manufacture a bootloader response. |
| [Hardware assumptions](../hardware/c706.md) | Generic reset chord, 0.5 s hold, unknown clock set, C606 IMU. | Use §§5–7 as hypotheses for measurement. Preserve H's verified C706 observations as separate evidence. |

### Golden UART vectors

**Synthetic offline fixtures**, in frame order within each line. Each includes
the CRC. These are examples, not a captured session or a sequence to send.
The first pair is mode request/reply, then power request/reason 6, identity,
F0, E click, A hold/release, battery, clock set/next tick, five sensor formats,
scan request/result, HR open/status/data, panel reset and GNSS wake.

```text
A5 0C 6F F1 02 01 24 01 FF FF 00 FF FF FF 41 2D
A5 0C 6F F1 04 01 24 01 FF FF 00 01 FF FF AD A6
A5 0C 6F F1 02 10 E2 02 00 00 00 01 00 00 C8 2D
A5 0C 6F F1 04 10 E2 02 00 00 FF 06 00 FF B4 8E
A5 0E 6F F1 04 01 01 01 4A 00 6B 00 FF 00 2A 0B 67 92
A5 0C 6F F1 04 10 F0 02 01 FF FF FF FF FF 95 5D
A5 0C 6F F1 04 10 49 04 00 FF FF FF 01 80 F2 E4
A5 0C 6F F1 04 10 49 00 00 FF FF FF 04 80 C1 DA
A5 0C 6F F1 04 10 49 00 00 FF FF FF 05 80 F0 E9
A5 0C 6F F1 04 00 52 FF FF FF 3C 0F 32 FF 8B 78
A5 0C 6F F1 02 00 53 FF 00 3A 0C 11 09 7E FA 24
A5 0C 6F F1 05 00 53 FF 01 3A 0C 11 08 7E 91 4E
A5 0E 6F F1 04 10 F1 00 01 02 03 04 05 06 12 34 83 5A
A5 0C 6F F1 04 10 F1 01 00 00 00 00 00 04 80 04
A5 0C 6F F1 04 10 F1 03 CA 08 14 9C 9A 00 D6 35
A5 0A 6F F1 04 10 F1 04 32 00 00 00 FC 8E
A5 08 6F F1 04 10 F1 0A C4 09 4F 92
A5 0C 6F F1 02 10 E1 02 00 0A 00 FF 00 00 40 5B
A5 0C 6F F1 04 10 F3 03 78 34 12 01 D8 01 27 2B
A5 0C 6F F1 02 01 17 78 34 12 01 00 19 00 92 76
A5 0C 6F F1 04 01 17 78 34 12 01 03 FF FF 99 F8
A5 0C 6F F1 04 78 00 01 02 03 04 05 06 07 52 01
A5 0C 6F F1 02 10 E2 02 09 00 00 02 00 00 7A 3C
A5 0C 6F F1 02 10 E2 02 07 00 00 01 00 00 89 E5
```

Offline check from the repository root (`PYTHONPATH=src`); tests framing,
CRC and arbitrary byte fragmentation separately from page interpretation:

```python
from pathlib import Path
from binascii import crc_hqx
from c706.devices.nrf import FrameParser, build_frame

spec = Path("docs/research/c706-companion-spec.md").read_text()
frames = [bytes.fromhex(s) for s in spec.splitlines() if s.startswith("A5 ")]
assert len(frames) == 24
parser = FrameParser()
for f in frames:
    assert f[1] + 4 == len(f)
    assert crc_hqx(f[:-2], 0) == int.from_bytes(f[-2:], "little")
    assert build_frame(f[4], f[5], f[6:-2], f[3]) == f
    got = [row for byte in f for row in parser.feed(bytes([byte]))]
    assert got == [(f[3], f[4], f[5], f[6:-2])]
    for split in range(len(f) + 1):
        split_parser = FrameParser()
        assert split_parser.feed(f[:split]) + split_parser.feed(f[split:]) == got
    assert not FrameParser().feed(f[:-1] + bytes([f[-1] ^ 1]))
assert FrameParser().feed(b"".join(frames)) == [
    (f[3], f[4], f[5], f[6:-2]) for f in frames
]
```

**Offline validation, 2026-12-28:** verified all 24 CRCs, round trips,
406 two-part splits (including empty parts), bytewise delivery, corrupt
CRC rejection and the concatenated stream. Recovered 25 and 27 transitions
for 1.142 and 1.156 respectively, and matched all 13 initial channel
configurations across builds.
The `calibration()` checks passed, including the thermistor anomaly.
The following targeted CPython suite passed 123 tests on the existing
implementation. Several tests encode older assumptions, including
`test_all_keys_hardware_reset` and `test_auto_power_off_conditions`.
Use the binary evidence and real traces to revise their expectations.

```sh
.venv/bin/python -m pytest -q tests/test_devices_nrf.py tests/test_devices_ant.py \
  tests/test_sim_nrf.py tests/test_diag_bringup.py tests/test_build_flash.py \
  tests/test_power_policy.py tests/test_power_log.py tests/test_power_sim.py \
  tests/test_power_shutdown.py tests/test_sensors_power_source.py
```

### Offline execution of the N74 application

**Tested in emulation, 2026-12-28.** Executed selected routines from the
hash-checked N74 1.142 in Unicorn 2.1.4, Cortex-M4 Thumb M-class. Load
the payload at `0x30000`, expand §1 into zeroed 64 KiB RAM, set SP to
`0x2000e5c8`, initialize the state table with `0x38a88`. Intercept scheduler
`0x33104` by copying each argument and running the Thumb callback FIFO
after its caller returns. Supply an explicit RTC count at `0x33218` and
drive GPIO IN at `0x50000510`. Record OUTSET/OUTCLR, WDT writes, SVC
arguments and serialized frames before transport. Timer creation, delays,
radio and other stack services, hardware reads and selected teardown
calls were mocked. The following are regression cases for an independent
implementation. They do not measure board timing, interrupt races, cell
current, actual watchdog expiry or the missing loader.

| Test stimulus | Observed result |
|---|---|
| Queue `02` via `0x38ab4` from state 1 with cached gauge 5%, then repeat from a fresh start at 6% | Remains in 1 at 5%; enters 5 at 6%. Events `06` and `02` with sufficient battery reproduce the two §5 start sequences. |
| Feed mode and power frames to `0x3cec0` in states 3 and 5 | Mode 1, then reason 4 or 6, identical node identity, F0 and a call to page `27` (stubbed). Repeating with type 1 repeats the exchange. State 5 with raw 1 matched vectors 4–6 byte for byte. |
| `0x38ccc`, `0x3c338`, then call `0x3c310` every 164 virtual ticks, first low sample = scan 1 | A single A press lasting 1–4 scans was ignored; 5 produced click at 11. At 118 scans click at 124; 119–121 produced release 5 alone six scans after the last low. At 150, hold 4 at 126 and 150, release 5 at 156. A and E taps of 10 scans with gaps 7, 12, 20, 26 or 30 each produced two singles. |
| All 31 nonempty simultaneous key masks, 2,000 scans each, start in 5 | Only B+C posted `0A`. C first held at 126, both held by 150. The first `0A` at 443 (~4.43 s) entered 2 and drove L7/H24, L12, D(10), H7. Subsequent `0A` at 736, 1029, 1322, 1615, 1908 had no transition. No SYSRESETREQ while held. After release, 120 idle scans and a new A hold, event `02` at 2246 wrote `0x05fa0004` to AIRCR. This exercises one software path; the manual's 20 s instruction remains separate. |
| `0x386c8` with synthetic charger reads, `0x387e0` for F0 | Reproduced §6 including field 3 at sample 61 → state 2/raw 0, field 0 at 50%/99% with permission → raw 1/0, failed reads with P0.27 low/high → raw 0/1. Temperatures 0.9 and 49.1 °C drove high; 2.51 and 47.49 low; 1, 2.5, 47.5 and 49 made no thermal change. |
| Start with cached charge state 0. Drop P0.30 and invoke `0x35980(30,3)`; separately keep P0.30 high with successful field 0 at 60% | Both paths in state 3 ran §5 shutdown and ended in 1. State 5 stayed in 5. Draining the falling edge before the next charge sample emitted raw 0 then 1; delaying dispatch until after sampling emitted 1 twice. |
| Set RTC using vector 11, then call `0x39a5c` with 3900 mV, 50% and thermistor service stubbed | Matched vectors 12 and 10, in that order. Rejected one second below `0x67eb7b2a`, accepted equality. Matched 2026 year-end, entry to and exit from leap day 2028. First report type 05, next 04. |
| `0x39bd8`, then a synthetic handoff entirely in memory | CONFIG=1, CRV=`0x50000`, RREN=1, interrupt enable, start, RR0 reload. Handoff scheduled `0x1000` ticks, P0.08/09 configuration 2. Calling `0x3aaac` issued SVC `3D(0,FFFFFFFF)` and `3C(0,B1)`, stored §3 markers, loaded the synthetic MSP and branched to the synthetic vector with no further observed WDT feed or AIRCR reset. |
| Independently substitute request byte `12` or `FF`; re-enter `0x38a88 → 0x3956a` manually with retained RAM | Each argument reached `0x2000ff10`. Marker recognition led to state 5 and the subsequent power exchange cleared the magic. Manual re-entry assumes the application runs again. No resident code was executed. |

**Additional 1.156 regression cases.** Execute the actual scatter loader
from `0x30200` up to main with prefilled RAM; compare expanded bytes with
§1 and verify zeroing up to `0x2000ec30`. In a second replay run the real
scheduler (`0x3c39c`, `0x33200`), byte assembly and queues with synthetic
device identity and intercepted hardware transport. Both request types
gave reason, F0, identity, page `27` in that order. The simpler FIFO
harness produced identity before F0. Accept both orders. See §§1, 3,
4 and 8 for the key, timer, failure, queue and radio cases. Neither
harness executed the resident loader.

### Improvements that preserve stock compatibility

Proposals for two endpoints we control. Keep extensions disabled with a
stock peer. In particular, never use the handoff, crash-acknowledgment or
power pages for capability discovery.

| Limitation | Proposed behaviour and acceptance criterion |
|---|---|
| Boot exchange tears down links | Separate initial power-up from reconnect. Exchange boot counters and a radio-ready indication. An ESP-only reboot should reattach to existing sensor bindings without a scan. |
| One route per ANT type | Assign each binding a short handle plus generation. Report full type, number, transmission type, network and timestamp on bind. Include the handle and sequence on each extended data page. Two HR sources with the same low ID byte must stay distinct through close/reopen. |
| Uncertain remote actions | Associate requests with an ID. Distinguish queued, sent, transport acknowledgment and remote result. After a timeout, never blindly repeat calibration or trainer commands. |
| Ambiguous F0 and coupled rate/charge setting | Expose supply, charger state, inhibition reason, cell mV, NTC, sample age and validity separately. Changing sample rate must leave charger policy unchanged. |
| Inferred motion and clock units | Specify axis orientation, counts per g, OTP, timestamps, UTC validity and reset cause. Publish sensor presence and per-stream drops. Verify independent rate changes under radio load. |
| Unknown BLE energy benefit | Compare steady-state and reconnect current with identical sensors managed by either processor. Qualify connection limits and ANT coexistence before moving BLE work to the companion. |

### Practical build plan and acceptance tests

1. **Reference model first.** Implement a deterministic event queue with a
   virtual RTC, both versioned matrices, retained-memory model and simulated pin
   history. Keep a board description for identity, pins, rail ordering, ADC
   calibration, I²C probes and optional radio features. Use fresh source and
   appropriate SDK licenses; keep proprietary images and credentials private.
2. **Host compatibility.** Replay the vectors in both directions. Test
   truncation at each boundary, noise, back-to-back frames, bad CRC, timeout,
   queue overflow, late identity, both reasons, RTC wrap/leap day and
   disconnected sensor. Verify no invalid message changes outputs. Preserve
   `$PAIR` GNSS wake behaviour and the host's 150 ms post-panel-reset wait.
3. **Standalone Nordic bench.** Use a recoverable nRF52832 development target
   with its own debug interface and known stack, disconnected loads and
   instrumented outputs. Verify safe boot, undervoltage refusal, key holds,
   reset chord, USB insertion/removal in every state, retained time and
   brownout behaviour. Do not copy the production address map onto a different
   stack. Measure CPU duty, sleep, worst UART latency and watchdog coverage.
4. **Sensors and power.** Test I²C retries, missing peripherals, stale flags,
   ADC offsets, invalid OTP, overtemperature, thermistor faults and gauge
   monotonicity. Confirm sensor units against a known pressure, six static
   orientations, dark/daylight, and reference thermometer. Independently
   validate safe hardware charge inhibition before any cell test.
5. **Radios.** Test passive discovery, type and address filters, repeated
   exchange, simultaneous profiles, channel-12 routing, high-byte device
   numbers, scan completion, BLE slot exhaustion and cancellation. Handle
   radio-stack errors without blocking power controls. Keep the update parser
   offline. A new update design should use authenticated images, an independent
   rescue path and boot confirmation with rollback.
6. **Outstanding evidence.** Highest value: matching resident image or service procedure,
   passive dual-direction UART timestamps on a spare, then schematic/continuity
   and controlled rail measurements. Record board, region, both versions,
   starting power state, key action, USB state and sample times. Redact serials,
   radio addresses, account details and locations. Version match alone never
   clears the recovery gate in §3.

## 10. Verified ESP backup procedure and limitations

**Verified on hardware 2026-12-28, owner's Mac.** Espressif native USB
Serial/JTAG `303A:1001`, flash ID `1940C8`. Legacy RAM stub throughput
was ~11 KiB/s. With esptool 4.14.0 and Espressif stub **2**, 32 MiB took
151.3 and 151.1 s (~217 KiB/s each, roughly 20× faster). See
[Espressif flasher stub PR 45](https://github.com/espressif/esp-flasher-stub/pull/45)
for USB short packet flushing. USB reconnection restored access after an
interrupted read; no special key sequence was needed on this unit. This is
ESP download-mode evidence only.

- esptool 4.14 defaults to stub 1. Select `--stub-version 2` or
  `StubFlasher.set_stub_subdir("2")` before loading the official RAM stub.
  The tested ESP32-S3 JSON SHA-256 was
  `9a8ad53a62a9db1164342d48fba2810a75bf0d1069d5973d8d521082a5756129`.
  The speedup comes from the RAM stub; chunking bounds retry cost.
- The owner-specific Mac wrapper required one matching USB device, fresh
  ROM connection, expected security flags, transport and flash ID. It checked
  the first 4096 bytes at `0x20000` against a prior probe and prevented
  idle sleep. It used `read_flash` only for persistent storage access.
- Each pass read 64 chunks of 512 KiB into its **own** cache, with per-chunk
  SHA-256 and length checks; the first chunk is always reread. Use fresh
  directories for every independent acquisition. Do **not** reuse this cache
  after a reboot, device change or stock use; a matching application prefix
  does not establish that NVS or other partitions are unchanged.
- Each pass was assembled independently. The repository's
  [bringup.py](../../tools/bringup.py) backup functions compared the hashes
  and retained one complete image with its partition files. The separate verifier
  checked the table and image digests. Keep `full.bin`, splits and
  `manifest.json` private; restrict permissions. Confirm a second independent
  copy before any future restore project. The staged Mac wrapper and verifier
  were not added to the repository. Its standard backup command has not been
  benchmarked with this workaround.

**Scope of the result:** complete, matching ESP SPI-flash reads and a
reproducible application-level specification for the available C706 images.
Nordic flash contents, loader policy, production radio configuration,
physical rail functions, some BLE data fields and exact
on-device timing remain unverified. These gaps preclude a claim of full
hardware equivalence or guaranteed UART recovery.

## 11. eMMC access and RAM reader feasibility

**Verified on hardware 2026-12-28:** a custom RAM-only ESP32-S3 reader
retrieved the two product records and directory metadata. The stock
ESP mounts the eMMC for its own use during startup. USB export requires a
separate path. The stock export identified here accepts writes. No external
disk or existing C706 eMMC export was found in the locations checked on the
owner's Mac. The visible `303A:1001` interface establishes USB Serial/JTAG
access. It does not establish mass storage availability during a normal
interactive boot. The acquisition used ROM RAM loading and raw SDMMC,
with no attempt to enter factory mode or export a writable disk.

### Selective retrieval on the owner's C706

**Result:** 14,942,208 user sectors of 512 bytes (**7,650,410,496
bytes**), FAT32. The two 368-byte product records were identical across
both files, both independent reads and a second inventory. Both passed
the layout checks and contained N74 **1.156**, N73 **1.967** (§2).
`BOOT/` and `APP/` were present with zero live directory entries.
`LOG/` was present with no eligible `YYYYMMDD.log` files. No log contents
were read. No inference about other log names, deleted files, free clusters
or hardware boot partitions is possible. No ride, route, map or account
file was requested. A stock automatic update would have lacked a candidate
in the checked directories at this snapshot.

**Method.** An owner-confirmed idle unit, one matching USB device and
an exclusive session. The custom image was a separate build from the
link test below: **92,384 bytes**, entry `0x40374eb0`, SHA-256
`27a376174fba1673810362170dd7ac15eeb839e0cb4ebd63a4921697fa50e801`.
Verified ELF load ranges, four RAM segments, checksum, digest and direct
call sites, then checked the Mac's copy. Used esptool 5.7.0 ROM
`load_ram`, no flasher stub. The application waits for a valid USB
request before card init. It uses slot 1, one-bit SDR at **400 kHz**
throughout, checks unused D1–D3 high, reads EXT_CSD twice, validates
capacity, sector addressing and partition, and issues only the commands
in the policy below. Failed transactions latch a stop. No card write
commands, flash programming, eFuse changes, nRF requests or on-device
filesystem mount were requested. The reader has no active application
watchdog; use a bounded host session. An external bus trace was unavailable.

Each 16-byte request contains `C7RQ`, sequence, LBA and CRC32. LBA
`FFFFFFFF` is hello. Each 536-byte reply contains `C7RS`, sequence, LBA,
status, sector count, 512 bytes and CRC32. Integers are LE32 and the
checksum covers all preceding bytes. The Mac client validates FAT chains,
directory names, duplicate entries, bounds and reread equality. The
inventory and the log-selection pass took 28 and 30 requests including
their hellos (15,456 and 16,560 wire bytes), plus a separate initial
hello. The two passes took **0.72 s** after that initial hello. This
does not predict sequential throughput. Tests included 34 host cases,
command allowlist mutations, 39 simulated init faults and seven simulated
read faults.

After a normal ESP reset, USB output included `SPI_FAST_FLASH_BOOT`,
`C706` and `AppDevInit`. USB enumerated again. This establishes a return
to stock startup; the stock application's own routine storage activity
was not instrumented. The Mac holds the results and the retrieved vendor
package privately. No proprietary binary or personal record is included here.

### Evidence from the installed ESP application

- **Mount.** `AppDevInit` configures the companion UART, then calls
  `MidVFSMount(1)` (`0x4200c068–7c → 0x4200daf0`). This precedes much
  of application startup. The host defaults at `+0x10d38c` select slot 1.
  `0x4200db71–bf` sets **40,000 kHz** as the host limit, four data lines,
  internal pull-ups, CLK **13**, CMD **14**, D0–D3 **16,17,18,15**
  respectively, and mounts `/sdcard` via `0x422e2910`. GPIO numbers here
  refer to the ESP. The clock limit does not establish the negotiated
  speed. H reports an 8 GB `MV3608` on another C706; determine actual
  capacity from the card.
- **Potentially destructive fallback.** The argument sets the mount
  configuration's first byte (`0x4200db48–61`), with 17 open files and
  `0x4000` allocation unit. Follow `0x422e29c3 → 0x422e2834 → 0x422e26e8`.
  FatFs results 13 or 2 and an enabled flag reach `partitioning card` and
  `formatting card` (`0x422e2716–27c1`). Other errors can return without
  formatting. No indication this happened on the owner's unit. Do not
  intentionally provoke a failed stock mount.
- **USB export.** The two confirmed callers of `MidUsbInit` are in
  factory handling (`0x420a1cd2`, `0x420a253b`). `0x42241cf4` merely reads
  the initialization flag. `0x42241d00` installs TinyUSB CDC and MSC,
  configuring drive 0 via `0x4224246c`. LUN 0 reports writable at
  `0x42242674`. `READ(10)` and `WRITE(10)` actually dispatch through
  `0x42242d83 → 0x4037c7d0 → 0x422e1334` and
  `0x4224346b → 0x4037c818 → 0x422e1354` to disk callbacks. The drive
  assignment is consistent with the mounted eMMC; enumeration and backing
  media were not verified on hardware. No automatic normal-boot export
  was established. The separate USB storage menu in c606-oss describes
  that project's firmware.
- **Acquisition risk.** Factory controls can initiate updates (§2).
  A `SemiTest` routine also opens `/sdcard/ModuleDataTest/hello.txt`
  with `w+` and writes `hello emmc!` (`0x421d982e–987a`). A host-side
  read-only mount cannot prevent firmware-side writes. Avoid the factory
  controls and automatic desktop mounts for preservation work.

### Offline link test, ESP-IDF 5.4.2

The §10 flasher stub accesses SPI flash. eMMC requires SDMMC transactions.
Espressif supports experimental [RAM applications](https://github.com/espressif/esp-idf/blob/v5.4.2/Kconfig#L203-L252)
and [ROM RAM loading](https://docs.espressif.com/projects/esptool/en/latest/esp32s3/esptool/advanced-commands.html#load-a-binary-to-ram-load-ram).
The existing successful stub run established this board's ability to run
RAM code over USB. An independent reader would replace the usual stub.

**Built and inspected offline, 2026-12-28.** In the project's pinned
[container](../../firmware/Dockerfile), linked an empty `app_main` with
`CONFIG_APP_BUILD_TYPE_RAM=y`, `CONFIG_APP_BUILD_TYPE_PURE_RAM_APP=y`,
unicore, size optimization, no console and no flash coredump. Forced
retention of SDMMC host init, slot init, transaction, clock, bus width,
card init, sector read, USB Serial/JTAG install, RX, TX, TX wait and
32 KiB aligned workspace in BSS. Verified linked symbols, image checksum
and appended SHA-256. The resulting **118,032-byte** binary had entry
`0x40375528` and four load segments:

| Destination | Bytes | Region |
|---|---:|---|
| `0x3fc9a800` | 25,496 | DRAM |
| `0x3fca91e0` | 420 | DRAM |
| `0x40374000` | 91,992 | IRAM |
| `0x600fe000` | 28 | RTC fast RAM |

The initial link failed: [DMA utilities](https://github.com/espressif/esp-idf/blob/v5.4.2/components/esp_hw_support/dma/esp_dma_utils.c#L147-L176)
require `esp_cache_get_alignment`, excluded by [pure-RAM component selection](https://github.com/espressif/esp-idf/blob/v5.4.2/components/esp_mm/CMakeLists.txt#L14-L28).
The test added the existing IDF `components/esp_mm/esp_cache.c` and
`components/hal/cache_hal.c` to their respective component targets after
`project()`. This resolved the dependency without changing the SDK or the
firmware project. This initial build tested size and linkage only. The
separate 92,384-byte reader above exercised ROM loading, USB and SDMMC.
RTC side effects and fault recovery still need bench tests.
Audit the exact loader version: [esptool 5.7.0](https://github.com/espressif/esptool/blob/v5.7.0/esptool/__init__.py#L672-L703)
has an isolated `load-ram` path. The [4.14.0 CLI](https://github.com/espressif/esptool/blob/v4.14.0/esptool/__init__.py#L909-L925)
can attach SPI flash even when skipping the flasher stub.

### Acquisition policy and remaining qualification work

1. **Qualify on a spare.** Use a dedicated RAM image, exclusive access
   to an idle card and the native USB Serial/JTAG peripheral. Ensure that
   the ESP reset needed for entry cannot interrupt a stock filesystem
   write. Verify startup and exit behaviour including unintended boot into
   stock. No VFS, FatFs, NVS, PSRAM, MSC, flash logging or companion
   commands. Verify eMMC VCC/VCCQ, pull-ups and reset levels before bus
   activity. Stop on unknown rail state. Never drive guessed enables.
2. **Constrain initialization.** Start at 400 kHz, slot width 1, SDR,
   maximum 20 MHz. Preserve host teardown flags while clearing 4/8-bit
   and DDR capabilities. Keep unused D1–D3 as inputs with verified
   pull-ups; the [slot driver](https://github.com/espressif/esp-idf/blob/v5.4.2/components/esp_driver_sdmmc/src/sdmmc_host.c)
   does not pull all unused lines high at width 1. This configuration
   avoids the [MMC CMD6 changes](https://github.com/espressif/esp-idf/blob/v5.4.2/components/sdmmc/sdmmc_mmc.c#L73-L163)
   for power class, timing and bus width. Generic [card initialization](https://github.com/espressif/esp-idf/blob/v5.4.2/components/sdmmc/sdmmc_init.c#L46-L93)
   still attempts an [SDIO CMD52 register write](https://github.com/espressif/esp-idf/blob/v5.4.2/components/sdmmc/sdmmc_io.c#L65-L80)
   before CMD0. This normally goes unanswered on eMMC. Omit SD/SDIO probes
   entirely for a strict reader.
3. **Enforce a local command policy.** Use a reviewed MMC-only sequence
   and enforce phase, opcode, argument, direction and length at the host
   transaction boundary. Initially allow only idle CMD0 with zero argument,
   CMD1/2/3/9/7 for identification and selection, CMD8 solely as a 512-byte
   EXT_CSD read with argument zero, CMD13 status and [CMD17 single-block
   reads](https://github.com/espressif/esp-idf/blob/v5.4.2/components/sdmmc/sdmmc_cmd.c#L631-L671).
   Reject everything else, including card switches, data-out, erase and raw
   host-supplied commands. Check a bus trace against the policy before use.
   Card reset and selection still change volatile state. The goal is no
   persistent host writes; no claim about internal flash management.
4. **Bound and verify reads.** Require MMC identity, sector addressing,
   512-byte logical sectors, user area selected and consistent EXT_CSD
   `SEC_COUNT`. Reject other modes. Use `count > 0`, `lba < capacity`,
   `count <= capacity - lba`, a fixed chunk limit and 64-bit byte offsets.
   Use internal DMA buffers and host-requested chunks with session ID,
   sequence, LBA, length and checksum. Bound timeouts and retries, yield
   under USB backpressure, and stop cleanly on disconnect or power faults.
   Keep personal identifiers off the console. No boot partitions, RPMB,
   raw NAND or nRF flash are included in a user-area read.
5. **Read the smallest useful set first.** Parse copies of partition and
   FAT metadata on the computer with strict bounds, loop checks and no
   repair. Fetch `CONFIG/ProductInfo.config` and `.bak` first, then the
   `APP/` and `BOOT/` directories in original order and relevant version/update log
   entries (§2). Verify by independent reread. A full image would need
   private storage, per-chunk hashes, independent passes and whole-image
   comparison. At the SPI stub's measured 217 KiB/s, 8 decimal GB would
   take **about ten hours per pass**. This is a planning example; neither
   the eMMC throughput nor the available power window is known.

**Why power is the main remaining risk:** two successful 151-second SPI
reads show the ESP can stay powered for minutes in the tested condition.
The nRF running state during those reads is unknown. The §9 tests show
that a cable-present input alone cannot guarantee continued operation in
state 3. A transition to no charge can run the shutdown sequence. The
ESP and eMMC may also have different supplies. Measure both rails over
ESP reset, downloader entry, long host stalls and charge-state transitions
on a recoverable setup. The selective read established the cached
version and staging state. It cannot establish independent
Nordic recovery without the missing resident code or service evidence.
