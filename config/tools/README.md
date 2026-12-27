# Tool table

Shared by all parts and projects. Opens in Excel or LibreOffice, UTF-8 encoding.

| File | Contents |
|---|---|
| `tools.csv` | tools: dimensions, order number |
| `rates.csv` | cutting data: one row per tool and material group |
| `sources.csv` | links to catalogs by short name |

WIDIA material groups: P1-P4 steel, M1-M2 stainless steel, K1-K2 cast iron, N1-N2 aluminium.

- `vc`: cutting speed used for calculation, m/min. For end mills and drills it is the lower limit in the
  catalog, for taps the starting value. `vc_max` is the upper limit.
- `feed`: mm/tooth for end mills, mm/rev for drills, reamers and boring. For a tap the feed equals the
  pitch.
- `cutting_length`: end mill, the cutting part; drill, the greatest depth; through-hole tap, the length
  including the neck.
- `status`: `datasheet`, a number from the catalog for this size; `analog`, taken from a similar tool
  named in `analog_of`; `assumption`, no source.
- `added_by`: `catalog`, filled from catalogs when the table was created; `agent`, found by Tool Finder.

The table holds numbers and links, not the catalogs themselves: catalog files are not put in git.
Spindle speed and feed per minute are calculated by `src/milling_agent/core/cutting.py`.

## Known gaps

- Only one boring head, D69-87, with a Capto C5 coupling: it needs a holder for the spindle. There are no
  boring bars for small holes.
- Cutting data for drills covers only P1 and N1.
- Drill point angle is estimated from the point height. Tap tolerance class is not given.
- The catalog gives reamer feeds for steel up to 750 N/mm2; the same values are used for other materials.
- Only one face mill, D63.
