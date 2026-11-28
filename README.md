# PyViz: offline Python IDE with a step-by-step code visualizer

PyViz is a Python IDE that runs in your browser on your own computer. Its **Visualize** button records a program once, then lets you step through it line by line. At each step it shows the variables, lists, objects and function calls, and explains in one plain-English sentence what the line just did.

Project for the Coding for AI Lab, M.Tech (AI), Bennett University.
Tanni Saha Puja (A26MTAI0011), under the guidance of Shivani Dhiman.

![Visualize tab: step 3 of a four-line program](docs/visualize-steps.png)

## Features

- **Run** (Ctrl+Enter): a live terminal with `input()` support, command-line arguments and a Stop button.
- **Visualize** (Ctrl+Shift+Enter): step forward and back with the arrow keys, play with Space, or jump to any step with the slider or the list of all steps.
  - Green marks the line that just ran, purple the line that runs next.
  - Each step has a sentence, for example "The sum of `a` and `b` is `10`, which is stored in `c`."
  - Variables that changed flash, and two names for the same list carry the same `#n` label.
- **Plots**: matplotlib figures appear after Run.
- **Problems**: live pyflakes checks for syntax errors and undefined or unused names.
- Open and save files, undo and redo, search, pip install, font size, light and dark themes, a resizable split.

![A function frame and a shared list](docs/visualize-function.png)

## Setup

You need internet only for this step.

```bash
pip install -r requirements.txt
npm install
```

## Run

```bash
python app.py
```

This opens http://127.0.0.1:8765. On Windows you can also double-click `start.bat`.

## How Visualize works

![Visualize pipeline](docs/visualize-pipeline.png)

1. `app.py` starts `engine.py trace` in a separate Python process, so a crash or an endless loop never freezes the IDE.
2. `engine.py` runs the code under `sys.settrace` and saves a snapshot of the stack, the variables and the output before every line. It stops after 1,000 snapshots.
3. `explain.py` pairs each snapshot with the next one, so a step means "this line just ran, and here is the state after it". It reads the line with the `ast` module to write the sentence.
4. The browser draws each step from the JSON it receives. Moving backwards re-runs nothing.

![Architecture](docs/architecture.png)

## Project files

| File | Role |
| --- | --- |
| `app.py` | FastAPI server: serves the page, starts child processes, streams Run output, runs pyflakes and pip |
| `engine.py` | Runs the user's code: normal mode for Run, traced mode for Visualize |
| `explain.py` | Turns snapshots into steps with one plain-English sentence each |
| `static/` | Page, styles and front-end logic (CodeMirror 5 editor served from `node_modules`) |
| `tests/test_engine.py` | Twelve automated tests of the Visualize engine |
| `workspace/` | Where your program is saved and run (created on first start) |

## Tests

```bash
python -m unittest -v tests.test_engine
```
