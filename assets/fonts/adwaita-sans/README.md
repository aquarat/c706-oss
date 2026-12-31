# Adwaita Sans (variable; fallback for symbols)

- File: `AdwaitaSans-VF.ttf`, a copy of `AdwaitaSans-Regular.ttf` (weight and optical-size
  axes) from Fedora 44's `adwaita-sans-fonts-50.0-1` package (upstream: GNOME, derived from
  Inter).
- Licence: SIL Open Font License 1.1, `OFL.txt` (copied from the package's LICENSE; copyright
  The Inter Project Authors, Renzhi Li, Jamie Gravendeel, Florian Müllner). No Reserved Font
  Name.
- Use: `tools/fontbuild.py` takes from it only the UI glyphs Noto Sans lacks (arrows, triangles,
  the check mark, the clockwise arrow). Its digits are proportional by default, so it is not
  used for numbers.
