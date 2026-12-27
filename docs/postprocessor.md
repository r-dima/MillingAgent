# Postprocessor

The toolpath generator produces a neutral program: operations, tools and moves. The postprocessor
turns it into G-code.

## What is in the repository

`src/milling_agent/post/generic.py` is a generic postprocessor for demonstration, not tied to a
machine. It writes simple G-code with common codes:

| Codes | Purpose |
|---|---|
| `G21 G17 G40 G49 G80 G90` | initial state |
| `G00`, `G01`, `G02`, `G03` | moves, and arcs with `I J` |
| `G54`-`G59` | work offset of the setup |
| `G43 H` | tool length compensation, H number equals T number |
| `G41 D`, `G40` | cutter compensation, D holds wear only |
| `G81`, `G83`, `G84`, `G85`, `G80` | drilling, tapping, reaming |
| `M06`, `M03`, `M05`, `M08`, `M09`, `M00`, `M30` | tool, spindle, coolant, stop, end |

**Do not run it on a real machine.** Every control needs its own postprocessor.

## How to add your own

1. Describe the machine in `config/machines/local.toml`, following `demo.toml`. If the file exists, the
   agents use it. It is not tracked by git.
2. Put a module in `src/milling_agent/post/`, for example `my_mill.py`, with a function
   `create(machine)` that returns an object with the method `generate(program) -> str`.
3. Name the module in `local.toml`: `post = "my_mill"`.

The checker `sim/gcode.py` reads the finished text and does not use the postprocessor's code. It
treats an unknown code as an error. The name of each operation must be on its own line in parentheses:
the checker uses it to split the program into operations.
