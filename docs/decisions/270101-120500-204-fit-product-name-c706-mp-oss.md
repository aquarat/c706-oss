# FIT files name the recording device "C706 MP OSS"

- Status: accepted
- Decided by: agent (integration session, owner's request)
- Date: 2027-01-01

## Context

The owner asked whether the FIT files identify the device that recorded them, for services
such as Strava, and said the identity should show that this is the "MP OSS" variant. The files
carried file_id and the creator's device_info with manufacturer 255 (development), product 706
and product name "c706-oss", and the firmware version as software_version.

Services name a device from the file_id's manufacturer and product numbers, looked up in their
own tables. Developers of other open projects report that Strava, intervals.icu and RideWithGPS
show no device, or "DEVELOPMENT", for manufacturer 255, with or without a product name (Garmin
FIT SDK forum; OpenTrailPaper pull request 81; no Strava documentation found that says it
reads product_name). A device name on Strava needs a manufacturer id registered with ANT+ and
a product mapping Strava adds on request.

## Decision

- file_id and the creator's device_info carry product name "C706 MP OSS" (16-byte field).
- The manufacturer stays 255 (development) and the product 706. Magene's manufacturer id (107)
  with the C706's product number might make Strava show "Magene C706", but it would say the ride
  was recorded by Magene's firmware, and it would still not say MP OSS.
- Nothing reads the product name back (the history, merge and retype do not), so earlier rides
  are unaffected.

## Consequences

Readers that show the file's product name (FIT tools, the FIT SDK's FitCSV, fitdecode) show
"C706 MP OSS"; Strava most likely shows no device, as before. A Strava device name is the
owner's call (an ANT+ manufacturer id, or Magene's ids).
