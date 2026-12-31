# Map packs and routing data on Cloudflare R2; city-centre map redraw times accepted

- Status: accepted
- Decided by: owner (2026-12-27)
- Date: 2026-12-27

## Decisions

- **Hosting:** region packs for the device, the phone's routing tiles and the catalogue go in a
  public Cloudflare R2 bucket behind a custom domain on one of the owner's Cloudflare zones (not
  `r2.dev`, which is rate-limited), filled monthly by CI as proposed in
  261227-232925-12-map-pack-hosting.md. Expected cost (R2 pricing
  checked 2026-12-27: $0.015/GB-month with 10 GB-month free per account, free egress): $0 for
  Great Britain, about $0.50/month for Europe. The free 10 GB is shared with the account's other
  buckets. The bucket, domain and a narrow CI upload token are set up when the pipeline exists.
- **Map speed:** estimated full redraws of dense city centres (155–320 ms on the S3, against a
  150 ms target) are acceptable; the owner notes Garmin units behave the same. Faster thick-line
  rasterisation stays on the roadmap as an improvement, not a blocker. Small pans already reuse
  the previous frame.
