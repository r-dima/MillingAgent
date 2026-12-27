# MillingAgent

A team of AI agents that takes a part drawing and prepares machining on a 3-axis mill: stock, setups,
operations with cutting data, and G-code.

> **This is a demo.** Tool overhang, vibration, spindle power and clamping force are ignored.
> Do not run the generated G-code on a real machine.

## Try it in a minute

No AI, subscription or keys needed. Requires Python 3.11 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m milling_agent.demo
```

![Drawing of the demo part](examples/demo_plate/demo_plate.png)

The command builds G-code for a demo cover plate, checks it in simulation and measures the part from
the G-code. Files are written to `out/demo/`; a ready sample is in
[examples/demo_plate/nc](examples/demo_plate/nc).

The decisions the agents normally make (reading the drawing, the plan, tool selection, the toolpath
task) were written by hand in advance and stored in `examples/demo_plate/*.json`. Cutting data,
toolpaths, G-code, simulation and measurement are computed for real. The live agents have not been
run on this part yet. To try them:

```bash
python -m milling_agent.agents.cam_orchestrator examples/demo_plate/demo_plate.png
```

## How it works

```
drawing -> Drawing Analyst -> Process Planner -> Tool Finder -> Toolpath Planner -> Independent QA -> G-code
                  ^                  ^                ^                 ^                  |
                  +------------------+----------------+-----------------+----- return -----+
```

- **Agents decide, code calculates.** The model chooses setups, workholding, tools and the order of
  operations. Cutting data, coordinates, toolpaths and G-code are computed by the program.
- **Finished G-code is checked in simulation:** gouges, leftover material, rapid moves through metal,
  bolts, the fixture plate, part mass. An offcut that nothing holds is also an error.
- **Independent QA reads the drawing again, blind.** Code measures the part from the G-code and
  compares it with that reading. If they differ, the part cannot be accepted, even if the agent agrees.
- **CAM Orchestrator** returns the work to whoever QA named, up to three times. After that a human
  decides.

## What has been verified

A steel plate with two slots and ten holes: M16 and M6 threads, H7 holes, a counterbore. The agents
went from the drawing to accepted G-code; the last run had no returns. 30 of 30 dimensions matched in
the G-code, and the mass was 7.37 kg against 7.4 kg on the drawing.

Before that, QA returned the programs twice: chamfers were being cut in the wrong places.

| Part | Status |
|---|---|
| Five agents and CAM Orchestrator | working |
| Tool table with sources | ready, some cutting data is assumed |
| 2.5D toolpaths | ready for plate-like parts with a convex contour |
| Bolts in offcuts and choice of workholding | code and tests ready, not yet run with live agents |
| Postprocessor | generic, not tied to a machine |
| Machine Docs Finder, Postprocessor Engineer | planned, see the architecture |

Agent reports, setup sheets and console messages are currently in Russian. Everything inside the
G-code is in English.

## Usage

Requires Python 3.11 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

### Everything in one command: CAM Orchestrator

Requires Claude Code installed and signed in with a Claude subscription. No API key is needed.

```bash
python -m milling_agent.agents.cam_orchestrator data/drawings/part.png
```

Put your own drawing in `data/drawings/`: that folder is not tracked by git. The command runs the
agents in turn. If Independent QA returns the work, the reasons go to the agents it named, and
everything that depends on them is repeated, up to three times. The result is `part_result.txt` next
to the drawing.

- It stops if something on the drawing is unreadable, a tool is missing, or only a human can decide.
  Write the answers in `part_answers.txt` and run the same command.
- A repeated run continues from where it stopped and redoes only what depends on changed data.
- `--fresh` starts again from the drawing. Human answers are kept.

The agents can also be run one at a time, as shown below.

### Drawing Analyst

```bash
python -m milling_agent.agents.drawing_analyst data/drawings/part.png
```

Reads PNG, JPG, WEBP and PDF. The result is written next to the drawing: `part_analysis.txt`.
Anything read with doubt becomes a question at the end of the file. If `evals/` holds a reference
with the same name, a comparison is printed.

A 3D model is optional. If a model with the same name (`part.step` or `.stp`) lies next to the
drawing, the agent takes from it what the drawing does not show: depth, side, through or blind. The
drawing always wins, and conflicts become questions. STEP support is installed once:
`pip install -e ".[cad]"`.

The agent's questions are in `part_answers.txt`, next to the drawing. Write the answers there.

### Process Planner

Runs after Drawing Analyst, with the same file:

```bash
python -m milling_agent.agents.process_planner data/drawings/part.png
```

Result: `part_process.txt` next to the drawing. Open questions do not stop it: it takes a fallback
option and says so.

### Tool Finder

Runs after Process Planner, with the same file:

```bash
python -m milling_agent.agents.tool_finder data/drawings/part.png
```

Picks tools from the tables in `config/tools`, with no internet access at this step. It lists what is
missing, looks for it in the catalogs from `config/catalogs.md`, and adds it to the same table marked
`agent`, so it is not searched for again. Speeds and feeds are calculated by code. Result:
`part_tools.txt` next to the drawing.

### Toolpath Planner

Runs after Tool Finder, with the same file:

```bash
python -m milling_agent.agents.toolpath_planner data/drawings/part.png
```

The agent turns drawing dimensions into geometry and sets depths, allowances and passes. Code builds
the toolpaths and G-code and checks them in simulation. No G-code is written until the check passes.
The result is in the `part_nc` folder next to the drawing: programs as `.nc` and `.txt`, and
`SETUP_SHEET.txt`. `--rebuild` regenerates the files from the saved task without the agent.

### Independent QA

Runs last, with the same file:

```bash
python -m milling_agent.agents.independent_qa data/drawings/part.png
```

1. The agent reads the drawing blind, without the result or the other agents' reports.
2. Code measures the part from the G-code files and compares it with that reading.
3. The agent decides: accept or return, and to whom.

If the measurements or the simulation do not match, the code will not let the part be accepted, even
if the agent agrees. Result: `part_qa.txt` next to the drawing.

## Structure

```
config/shop_rules.md        the process engineer's rules
config/catalogs.md          where to look for tools
config/machines/            machine parameters
config/tools/               tools, cutting data and links to sources
data/drawings/              drawings (not tracked by git)
data/catalogs/              tool catalogs (not tracked by git)
examples/demo_plate/        demo drawing, decisions and finished G-code
docs/                       specification, architecture, postprocessor
evals/                      references for checking agents (not tracked by git)
src/milling_agent/agents/   agents and their common rules
src/milling_agent/core/     calculations and data models, no LLM
src/milling_agent/cam/      toolpaths
src/milling_agent/post/     postprocessors
src/milling_agent/sim/      G-code parsing and material removal
src/milling_agent/report/   setup sheet
tests/                      tests
```

## Before a commit

```bash
ruff format . && ruff check . && mypy && pytest
```

## Documents

- [Specification](docs/spec.md)
- [Architecture](docs/architecture.md)
- [Postprocessor](docs/postprocessor.md)
- [Agent rules](src/milling_agent/agents/RULES.md)

## License

[MIT](LICENSE). Tool names and part numbers belong to their manufacturers; this project is not
affiliated with them.
