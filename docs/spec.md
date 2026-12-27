# Demo specification

**Input:** a part drawing and a tool catalog.

**Output:**
1. stock size and material mass per part;
2. number of setups;
3. a description of each setup: part position, which side is up, work zero, what is machined;
4. operations in order: tool, spindle speed, feed, depth and width of cut;
5. G-code, one file per setup, with a `.txt` copy;
6. a `.txt` setup sheet: how many setups, in a vise or on a plate;
7. if the part is held on a plate, the program that prepares the plate.

**Scope:**
- milling machines only, 3 axes;
- prismatic parts: faces, contours, pockets, holes, threads;
- cutting data comes from a catalog, the model does not invent it;
- a dimension the agent read with doubt is confirmed by a human.

**Not considered (ideal world):** overhang, vibration, power, clamping force, wear.

**Planned:** finding machine documentation by machine name, and a postprocessor for it.

## Open questions

- A real machine. The current one is notional: 760 × 400 × 500 mm, 12,000 rpm.

## Rules confirmed by the process engineer

Machining rules are in `config/shop_rules.md`; Process Planner reads them. The rest:

- If a tool has no cutting data, it may be taken from a similar one, marked `analog` with that tool
  named.
- Cutting data marked `assumption` (no source) is allowed only for the demo plate.
- Spindle speed is always a whole number.
- WIDIA is the main catalog; reamers and spot drills are GARANT.
- The repository contains a generic postprocessor, see `postprocessor.md`. A working one is written only
  if the machine has none, and a human approves it.

## Holding the part on a plate

Process Planner chooses the scheme: it compares options and writes the comparison in the plan. Code
computes bolt positions and checks that the part and every offcut are held by at least two bolts (or
one bolt and two pins) during every operation.

- Bolts in the offcut corners, heads recessed. The corners are not turned into chips; they stay on
  their bolts.
- Bolts in a disc inside a large hole. The disc is cut out as a ring and removed at M00.
- Bolts through finished holes in the part, with a washer on top.

There is no vacuum plate; the generator does not support one.
