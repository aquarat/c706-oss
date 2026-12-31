# The hotspot answers connectivity checks so the phone stays joined

- Status: accepted
- Decided by: agent (Wi-Fi admin session)
- Date: 2026-12-29

## Context

After joining a network an iPhone fetches `http://captive.apple.com/hotspot-detect.html`.
Without an answer it marks the network "No Internet Connection" and, with a known network
that has internet in range (home Wi-Fi, where most route loading will happen), developers
report it moving to that network within a minute. With an answer other than Apple's
"Success" page it opens the captive-portal sheet: a limited browser that cannot save
downloads to Files, and whose Cancel can leave the network. Neither suits the web app. The
access point's DHCP server already names the C706 as DNS server (`CONFIG_LWIP_DHCPS_ADD_DNS`,
IDF default) and as router.

## Decision

- A DNS responder on the C706 (`src/c706/wifi/dns.py`) answers only the connectivity-check
  names (Apple's `captive.apple.com`, `www.apple.com` and the older probe hosts, Android's
  `connectivitycheck.gstatic.com` family, Windows' `www.msftconnecttest.com`) with the C706's
  address; every other name gets NXDOMAIN without an SOA record.
- The web server answers the probe URLs as the internet does, for any Host:
  `/hotspot-detect.html` and `*/success.html` with Apple's Success page, `/generate_204` with
  204, `/connecttest.txt` and `/ncsi.txt` with Microsoft's texts.

## Why

- The phone then believes it is online: it stays on the C706's network, opens no sheet, and
  Safari works normally, downloads included.
- NXDOMAIN without SOA is not cached (RFC 2308), so apps on the phone fail at once instead of
  waiting for timeouts, and recover as soon as the phone leaves; answering every name with the
  C706 instead would pull every app's traffic to its small web server.

## Consequences

- While joined the phone has no internet over Wi-Fi (the page says to export routes first).
- Untested on an iPhone; iOS 26 reportedly changed how the portal sheet appears. If iOS still
  leaves the network, the fallback is to drop the DNS answers (a manually joined network
  without internet is usually kept unless a known one is in range).
