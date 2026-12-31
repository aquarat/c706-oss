# Noto Sans (variable, weight 100..900 and width 62.5..100)

- File: `NotoSans-wdth-wght.ttf`, a copy of `ofl/notosans/NotoSans[wdth,wght].ttf` version
  2.015 from https://github.com/google/fonts (fetched 2026-12-28, SHA-256
  `bfb7bb691513f12e734dc346c03a03f784912432d7e3fa8e56efcf906fe86b3d`; upstream:
  https://github.com/notofonts/latin-greek-cyrillic).
- Licence: SIL Open Font License 1.1, `OFL.txt` (from the font's own name table). Noto has no
  Reserved Font Name.
- Why: the digit fonts (`num*`) are built from it at width 62.5 (ExtraCondensed), weight 700.
  The digits keep Noto's shapes and tabular widths but are about 20 % narrower than the
  normal width (advance / digit height 0.63 instead of 0.78), so a width-bound field cell
  gets taller digits (decision 261228-110636-26-condensed-digits-and-field-sizing).
- The text fonts (`ui*`) still come from `../noto-sans/NotoSans-VF.ttf`.
