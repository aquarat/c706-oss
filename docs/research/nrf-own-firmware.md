# Our own nRF firmware: desk study

Date: 2026-12-28. Status: desk study only; nothing here is verified on a C706. The owner does
not want to open the device, so the only acceptable install and recovery path is the vendor's
own update path (the ESP32 updating the nRF over their UART), not SWD.

## What is known

- **The C706's nRF is not identified.** The C606 notes in the public `patrikduksin/cycling`
  repository (`devices/c606/research/hardware.md`, `firmware.md`, `companion.md`) identify the
  C606 companion as an **nRF52810**, from the header of the vendor's nRF update image
  (`NRF52810_APP`, flash base `0x12000`); they have not read the chip back. Their open issue
  #310 asks the same questions for the C706. Nordic's 2022 press release names an nRF52840 in
  the C406 Pro, which says nothing about the C706.
- **The vendor updates the nRF from the ESP32.** c606-oss HARDWARE.md: "Upgradable from the
  ESP32 ('Upgrade Slave MCU')". The nRF sits on UART2 (TX 42 / RX 41, 115200) with the
  `A5 N 6F …` CRC-16/XMODEM framing we already use; the boot handshake starts with
  `24 01 FF FF 00 FF FF FF`, which the vendor calls "query slave mode" (plausibly application
  vs bootloader; unconfirmed).
- **Vendor update files are not signed.** On the C606 the update container is XOR-obfuscated
  (repeating key `9a 92 45 42`) with a CRC-16/XMODEM trailer; type N21 holds the ESP32 app,
  N22 the nRF app. The stock downloader also checks MD5. None of this authenticates the
  publisher (cycling `firmware.md`). Whether the **nRF's own bootloader** checks a signature
  is not known: that is the deciding question.
- **The vendor nRF image is obtainable**, at least for the C606, from the vendor's update
  packages. That matters twice: it is our restore image, and studying it gives the pin map
  and the full command set.
- An application base of `0x12000` on an nRF52810 fits an ANT-only SoftDevice (S212 family)
  below it, which would mean the nRF has **no BLE stack**, so no BLE DFU: recovery would go
  through the ESP32 only. Inference, not checked.

## What we would gain

- ANT+ without the vendor's limits: several sensors of one type, every page, transmit
  (Quarq zero over ANT+, FE-C trainers, lights), any device type, no 8 s rule.
- A documented power, key, charger and RTC interface we control (RTC write, charger state).
- Battery: moving BLE sensor work to the nRF would save power on the ESP32, but only if the
  chip and SoftDevice allow BLE (an nRF52810 with 24 KB RAM and an ANT-only SoftDevice would
  not). Do not count on it.

## Risks

- The nRF switches the ESP32's power and resets it. A replacement that boots but never powers
  the ESP32 leaves nothing able to reflash it, short of opening the case. Recovery through the
  vendor path depends on the nRF bootloader surviving and being reachable when our application
  is bad (invalid-app fallback, a key combination at power-on, or a watchdog).
- A signed nRF bootloader ends the idea (we cannot sign images) unless it has a flaw.
- The vendor's ESP32 firmware may push its own nRF image when it sees an unknown version. That
  is good for reverting and needs to be understood before installing ours.
- ANT licensing: Nordic's ANT SoftDevices come from thisisant.com after registration; the
  ANT+ network key needs the (free) ANT+ adopter agreement and must not be published, so a
  public build takes the key from a private build secret. Exact terms to be checked before
  any build. The nRF firmware should carry its own licence, separate from the GPL ESP32 code.

## Plan

1. Outsourced reverse-engineering study (brief below) of the C706 update packages and the
   vendor ESP32 application: chip, SoftDevice, bootloader behaviour, update protocol,
   recovery, pin map.
2. Day one on our unit: read the nRF version over UART (`docs/hardware/bring-up.md`); the
   flash backup gives the vendor ESP32 app, which contains the updater.
3. Decide go / no-go on the report. On go: a drop-in replacement that speaks the existing
   UART protocol first (the ESP32 side barely changes and each part can be compared with the
   vendor's), then the ANT+ improvements.
4. Never install our nRF image without a tested restore of the vendor image through the same
   path.

## Brief for the outsourced reverse-engineering agent

Goal: find out whether a custom nRF application can be installed on a Magene **C706** through
the vendor's own update path (ESP32 → nRF over UART), and recovered the same way if it fails,
without opening the device. Read-only work on files; no device is written.

Answer, with evidence (file, offset, function, quoted bytes) and a confidence level for each:

1. **Images:** get the current and some older C706 update packages (OnelapFit / Magene update
   server) and unpack them (C606 format: XOR key `9a 92 45 42`, CRC-16/XMODEM trailer, types
   N21 ESP32 / N22 nRF; see `patrikduksin/cycling` `devices/c606/research/`). Which nRF chip,
   flash base, SoftDevice and version (FWID), and whether a bootloader or SoftDevice is ever
   shipped.
2. **Updater:** in the vendor ESP32 app, the "Upgrade Slave MCU" path: how it enters the nRF
   bootloader (is `24 01 FF FF 00 FF FF FF` "query slave mode" app vs bootloader?), the
   transfer protocol (Nordic serial DFU / SLIP, or custom over the `A5 … 6F` frames), chunk
   size, and what is checked (CRC, MD5, signature) on each side.
3. **nRF bootloader:** does it verify a signature or only a CRC? What happens when the
   application is invalid or crashes: does it stay in the bootloader? Does it keep the ESP32
   powered meanwhile? Is there a forced entry (keys at power-on, magic value)? Any BLE DFU?
4. **Vendor behaviour:** does the ESP32 app check the nRF version and push its own image
   automatically? (Our restore path.)
5. **The nRF application:** pin map and duties (keys, ESP32 power and reset, panel reset,
   GNSS power, charger, fuel gauge, RTC, IMU/baro bus) and its complete UART command set, as a
   spec for a compatible replacement. Our known commands: c606-oss `docs/HARDWARE.md`.

Deliverable: one markdown report answering 1-5, plus a go / no-go on "install our own nRF
application over UART with a guaranteed recovery path", and the remaining risks.

Rules: read-only; never write to any device, never run vendor update tools or esptool write
commands; do not publish or commit vendor binaries (report SHA-256 hashes and offsets only);
keep any ANT+ network key out of the report; label every claim as observed, inferred or
guessed.

## Sources

- [patrikduksin/cycling issue #310](https://github.com/patrikduksin/cycling/issues/310) and
  its `devices/c606/research/` pages (firmware, hardware, companion).
- [Nordic: Magene C406 Pro uses the nRF52840](https://www.nordicsemi.com/Nordic-news/2022/11/Magenes-GPS-bike-computer-uses-nRF52840-SoC).
- [Nordic Serial Secure DFU bootloader (nRF5 SDK 16)](https://docs.nordicsemi.com/bundle/sdk_nrf5_v16.0.0/page/sdk_app_serial_dfu_bootloader.html):
  images are signed (ECDSA P-256 by default) with a key compiled into the bootloader.
- c606-oss `docs/HARDWARE.md` (nRF row, UART framing).
