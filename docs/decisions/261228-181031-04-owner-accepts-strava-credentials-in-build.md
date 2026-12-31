# Owner: Strava credentials built into the app

- Status: accepted
- Decided by: owner (2026-12-28)
- Date: 2026-12-28

## Decision

The owner accepts 261228-133311-34: the Strava client ID and secret go into the owner's own
TestFlight build from an untracked xcconfig (filled by CI from the owner's
secret store), with no token broker. This is normal for a single-user app;
a broker is needed only if the app is ever distributed to other people.
