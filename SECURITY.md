# Security

Please report vulnerabilities privately through GitHub's private vulnerability reporting
(the repository's **Security** tab, **Report a vulnerability**), not in a public issue.

What is in scope:

- the firmware's network side: the Wi-Fi hotspot and its upload pages, the TCP and BLE link to
  the phone (authentication, framing, file transfer), map and pack downloads (HTTPS, size and
  hash checks);
- the iOS app's handling of links, shared files and the Strava tokens;
- the host tools that talk to a device (`tools/flash.py`, `tools/c706sync.py`).

There is no bug bounty. Reports are answered as time allows; fixes are released with the next
export of the repository. This is a hobby project: it comes with no warranty (`LICENSE`).
