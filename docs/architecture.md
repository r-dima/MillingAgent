# Architecture

Rule one: **agents decide, code calculates.** The LLM never writes coordinates, cutting data or
G-code.

Rule two: **agents invent nothing.** No source means a question for the human. The common text in
`src/milling_agent/agents/RULES.md` comes first in every agent's instructions.

Agents are launched by `agents/claude.py`: Claude Code without a dialogue, on a subscription, no API
key. An agent sees only the folder with its input files and can only read. The answer follows a
schema, and code writes the files.

```
drawing ─> Drawing Analyst ─> Process Planner ─> Tool Finder ─> Toolpath Planner
                                                                      │
                                       toolpaths and cutting data (code) ─> postprocessor (code)
                                                                      │
                                 simulation (code) ─> Independent QA ─> done or returned
```

| Agent | Decides | Status |
|---|---|---|
| CAM Orchestrator | who gets the work, when to ask a human | ready |
| Drawing Analyst | what is on the drawing: dimensions, features, tolerances, material | ready, 19 of 19 dimensions on the test plate |
| Process Planner | stock, setups, workholding, order of operations, what tools are needed | ready |
| Tool Finder | the specific tool, its dimensions, cutting data and catalog page | ready |
| Toolpath Planner | geometry from the drawing, strategy, depths, allowances, passes | ready |
| Machine Docs Finder | which documentation belongs to the machine | planned |
| Postprocessor Engineer | a postprocessor based on the documentation found | planned |
| Independent QA | accept or return, and to whom | ready |

## Boundaries

- Process Planner says what tool is needed. Tool Finder looks first in the `config/tools` table,
  shared by all projects, with no internet access. Catalogs are opened to it only for what the table
  lacks, and what it finds is added to the table. Catalogs are not stored in git.
- If recommended Vc and fz exist, Tool Finder uses them. If not, it takes them from a similar tool,
  marks them `analog` and names that tool. If there is no similar tool either, it asks a human.
- Spindle speed and feed are always calculated by code (`core/cutting.py`), not by the model.
- A 3D model (STEP) is optional. Code reads it (`core/model3d.py`) and the agent gets the numbers.
  Dimensions always come from the drawing; the model only supplies what the drawing lacks.
- Coordinates are computed by code (`cam/shapes.py`): the agent gives drawing dimensions, and an
  invented number is rejected. This does not catch mirrored positions; Independent QA checks those.
- Finished G-code is checked in simulation (`sim/verify.py`): all setups in sequence, the plate, pins,
  bolts, clamps, vise jaws, and the mass from the drawing. If it fails, no G-code is written.
- Process Planner decides how the part is held on the plate: where, how many and which bolts, and
  during which operations. Code computes the positions in offcuts (`cam/bolts.py`). After every
  operation the simulation splits the metal into pieces (`sim/pieces.py`): if a piece is held by fewer
  than two bolts (or one bolt and two pins), the plan or the task is returned.
- Code checks the plan (`core/plan_check.py`): whether every feature is machined, whether a hole is
  drilled before reaming and tapping, whether the tap drill is right. A plan with errors goes back to
  the agent.
- Questions from all agents and the human's answers are in one file next to the drawing,
  `*_answers.txt`.
- A working postprocessor is closed to changes. A new one is approved by a human.
- Code assembles the setup sheet from the agents' decisions. An error in the text of a decision goes
  back to its author; a missing section means a change in `report/setup_sheet.py`.
- Independent QA first reads the drawing blind, then code measures the part from the G-code files
  (`sim/measure.py`). If they differ, the part cannot be accepted, even if the agent agrees.
- Independent QA receives only the drawing, the human's answers, the shop rules and the finished
  result, without the other agents' reasoning. It has the right of veto.
- CAM Orchestrator (`agents/cam_orchestrator.py`) is code, not a model: Independent QA decides who gets
  the work back, and the order and repeats follow from the files that changed. Only the agent doing the
  work receives the reasons for a return; the inspector does not see its previous verdict.
- If toolpaths cannot be built from the plan, the reasons go back to Process Planner.
- Returns are limited to three per run. After that a human decides.

## A new machine, planned

Done only if the machine has no postprocessor.

1. A human gives the machine name.
2. Machine Docs Finder looks for documentation: first by exact model, then by description and name. If
   sources contradict each other, the one found by model is taken as correct.
3. Postprocessor Engineer receives the documentation and writes a postprocessor.
4. A human approves the result.

## Common formats

- `core/drawing.py`, `DrawingReport`: what was read from the drawing, with questions.
- `core/plan.py`, `PlanDraft`: the Process Planner's plan with setups, operations and required tools.
- `core/strategy.py`, `ToolpathDraft`: the Toolpath Planner's task for the toolpath generator.
- `core/inspection.py`: the independent reading of the drawing and the QA verdict.
- `core/process.py`, `ProcessPlan`: setups and workholding. Holding a part on a plate is not accepted
  without a program that prepares the plate.
- `core/program.py`, `SetupProgram`: a setup program not tied to a machine. The toolpath generator can
  be replaced with a CAM system, or the control changed, without touching the rest.
