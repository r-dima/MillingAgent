# Shop rules

Confirmed by a human process engineer. Process Planner must follow them and refer to them by number.
Only a human adds a new rule.

1. 3-axis milling machine only.
2. Plate from sheet: 1 mm thickness allowance per side.
3. Outer contour allowance: 5 mm per side. Accepted for the demo plate.
4. Process Planner chooses the number of setups and the workholding: it compares options and explains
   the choice.
5. A large precise hole: rough with an end mill, finish with a boring head. If a disc is left inside on
   bolts, the support under it is in the way of the head: then finish with an end mill in a circle with
   `G41`.
6. Requirements for holding a part on the fixture plate:
   - the part is pressed down firmly: not only at the edges but also in the middle;
   - an offcut that separates during cutting is held by its own bolts so that it is not torn out. A
     guideline: 2 bolts in each corner and 4 in the disc in the middle. This is not dogma; another way
     is fine if justified;
   - bolts in offcuts are recessed below the finished face so that it can be milled;
   - bolts go in from the top into threads in the plate, nothing is fastened from below, and old answers
     about bolts from below no longer apply. A smaller bolt passes through a threaded hole: M12 through
     M16;
   - there is no vacuum plate at present.
7. If the part is held on a fixture plate, a program to prepare the plate is required.
8. Changing bolts or clamps within a program: M00 stop.
9. Overhang, vibration, power and clamping force are not considered.
10. Operation names and messages in the G-code are in English, without transliteration.
11. The fixture plate is always there: rolled aluminium 50 mm thick, already fastened to the machine
    table. Do not ask whether it exists and do not describe how to fasten it. Nothing sticks out on top
    and there are no clamps on it.
12. The person at the machine decides about wear and changing inserts. Agents do not write or ask about
    it.
13. The operator brings a dimension into tolerance: measures during setup and enters corrections in the
    offsets. Agents do not assign setting dimensions. For this the G-code must contain length
    compensation `G43 H` for every tool and cutter compensation `G41 D` on finishing passes along
    contours, slots and round walls.
14. Holes in the fixture plate are blind. For a bolt: thread depth 1.5 bolt diameters, hole depth 2
    bolt diameters. For M12: 10.2 drill to 24 mm, thread to 18 mm.
