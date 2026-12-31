# Postcodes from Code-Point Open: no licence obstacle; Northern Ireland left out

- Status: accepted
- Decided by: agent (postcodes session), on the owner's condition: "postcodes are a very
  common way of getting around GB, so that would be a nice thing to have. But I'd like to
  release this as open source, so if the post codes will cause licensing issues let's leave
  it."
- Date: 2026-12-30

## Context

A postcode lookup on the device needs a table of postcodes and positions. The firmware is
GPL-3.0-or-later and is to be released as open source; the packs are hosted publicly beside
it (map and routing data under the ODbL, elevation under the Copernicus DEM licence). The
candidate is Ordnance Survey's Code-Point Open: every postcode unit of Great Britain with a
National Grid position.

## What was read (2026-12-30, the primary sources)

- **The product's own licence file**, `Doc/licence.txt` in the Code-Point Open CSV archive
  of release 2026-11 (downloaded from the OS Downloads API, MD5 as the API gives it):

  ```
  ORDNANCE SURVEY DATA LICENCE

  Your use of data is subject to terms at www.ordnancesurvey.co.uk/opendata/licence.

  Contains Ordnance Survey data © Crown copyright and database right 2026.

  Contains Royal Mail data © Royal Mail copyright and database right 2026.
  Contains National Statistics data © Crown copyright and database right 2026.
  ```

- `www.ordnancesurvey.co.uk/opendata/licence` redirects to **the Open Government Licence
  v3.0** at The National Archives
  (`nationalarchives.gov.uk/doc/open-government-licence/version/3/`), read in full:
  - "You are free to: copy, publish, distribute and transmit the Information; adapt the
    Information; exploit the Information commercially and non-commercially for example, by
    combining it with other Information, or by including it in your own product or
    application."
  - "You must (where you do any of the above): acknowledge the source of the Information in
    your product or application by including or linking to any attribution statement
    specified by the Information Provider(s) and, where possible, provide a link to this
    licence". With several providers, "you may include a URI or hyperlink to a resource that
    contains the required attribution statements."
  - It does not cover, among others, personal data, logos, "third party rights the
    Information Provider is not authorised to license", and trade marks.
  - Non-endorsement: no right "to use the Information in a way that suggests any official
    status or that the Information Provider and/or Licensor endorse you or your use".
  - "These terms are compatible with the Creative Commons Attribution License 4.0 and the
    Open Data Commons Attribution License".
- **OS's copyright acknowledgements page**
  (`ordnancesurvey.co.uk/customers/public-sector/public-sector-licensing/copyright-acknowledgments`):
  for OS OpenData "Contains OS data © Crown copyright [and database right] [year]", "The
  same acknowledgement should be included in any sub-licences of the data that you grant,
  including any further re-use", and for Code-Point Open the National Statistics statement
  in addition.
- **OS's Code-Point Open pages** (`ordnancesurvey.co.uk/products/code-point-open`,
  `docs.os.uk`): "Free to use for everyone"; coverage Great Britain; "Northern Ireland
  postcodes aren't included in Code-Point Open"; published in February, May, August and
  November.
- **The OS Downloads API** (`api.os.uk/downloads/v1/products/CodePointOpen`): the archive
  downloads without an account or key.
- **ONS, "Terms and conditions of supply"** (`ons.gov.uk/methodology/geography/licences`),
  for the ONS postcode products, which do hold Northern Ireland: "Our postcode products
  (derived from Code-Point® Open) are subject to the Open Government Licence", but for
  postcodes starting "BT": "We only issue a Northern Ireland End User Licence (for internal
  business use only) with the data", commercial use needs a licence "direct from Land and
  Property Services", and re-use excludes "logos or Northern Ireland data".

## Decision

**There is no licensing obstacle, so postcodes are built** (decisions 261230-201000-171 and
261230-202000-172).

(a) **The open-source release of the code.** None. The data is not in the repository: the
builder downloads it. The code that reads it is the project's own, GPL-3.0-or-later. The
OGL puts no condition on software that uses the data other than the acknowledgement, which
the firmware shows (Menu > About, the web app) from the installed file's own metadata. The
tests hold eleven rows of the data (public buildings' postcodes with their grid positions)
and ten OSTN15 test points, each with its acknowledgement in the file; the OGL allows that
with the acknowledgement.

(b) **Hosting the derived file publicly beside the other packs.** None. A re-encoded table
is an adaptation, which the OGL allows to be published and distributed, for any purpose, by
anyone, on the one condition of the acknowledgement. The OGL does not ask that an adaptation
be offered under the same licence, and it puts no restriction on combining: the postcode
file sits beside ODbL and Copernicus files as a separate file (nothing of it is merged into
them), which neither of those licences touches. Royal Mail's rights in the postcodes are
licensed to OS for this product and passed on in it under the OGL with Royal Mail's own
acknowledgement line; that is how the ONS publishes its products derived from it too.

**The acknowledgement is the three lines of the archive's licence file, word for word, with
the year the archive gives** (the builder copies them from `Doc/licence.txt` and stops if
that file has changed shape or no longer names the OS OpenData licence), with the licence's
name and address. They are in: the file's metadata, the catalogue entry, the pack host's
`LICENCE.txt`, Menu > About ("Postcode data") and the web app's Device tab.

**Northern Ireland is left out.** The only source found for BT postcodes is licensed for
internal business use, not for redistribution. The device says "Northern Ireland postcodes
are not included" for a BT postcode. Guernsey, Jersey and the Isle of Man are not in
Code-Point Open either and get the same sentence with their name.

**No endorsement is claimed**: the notices name the data's sources and nothing else; no OS
or Royal Mail logo or product name is used as the feature's name ("Postcode").

## Not decided here, for the owner to know

- The licence and the acknowledgement were read by an agent from the public texts on
  2026-12-30. It is not legal advice. OS OpenData under the OGL is among the most widely
  re-used open data sets in the country (OpenStreetMap itself takes OS OpenData), which is
  why no doubt was found.
- The year in the acknowledgement follows the release: each new build takes the archive's
  own lines, and `LICENCE.txt` on the host is updated with it.
- "Postcode" and "Royal Mail" are Royal Mail's trade marks; the feature uses "postcode" as
  the ordinary word for the thing, as OS's own product pages do.

## Consequences

- `tools/postcodes/build.py` refuses to write the download or its output inside the
  repository.
- docs/design/packs.md has "Data licences": every third-party data set the packs carry,
  with its licence and notice, for the open-source release.
