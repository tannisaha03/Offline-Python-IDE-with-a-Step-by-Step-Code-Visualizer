import builtins
import inspect
import io
import json
import os
import runpy
import sys
import traceback
import types
import warnings

from explain import build_steps, short

FILENAME = "main.py"
MAX_STEPS = 1000
HIDDEN = (types.ModuleType, types.FunctionType, type)
warnings.filterwarnings("ignore", ".*non-interactive")  # plt.show() under Agg; figures go to the Plots tab


def save_plots(plot_dir):
    plt = sys.modules.get("matplotlib.pyplot")
    if plt:
        for i, num in enumerate(plt.get_fignums()):
            plt.figure(num).savefig(os.path.join(plot_dir, f"plot_{i}.png"), dpi=110, bbox_inches="tight")


def run(path, plot_dir, args):
    sys.argv = [path, *args]
    code = 0
    try:
        runpy.run_path(path, run_name="__main__")
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0
    except BaseException as e:
        tb = e.__traceback__
        while tb and tb.tb_frame.f_code.co_filename != path:
            tb = tb.tb_next
        traceback.print_exception(type(e), e, tb)
        code = 1
    finally:
        sys.stdout.flush()
        save_plots(plot_dir)
    sys.exit(code)


def encode(v, seen=frozenset(), depth=0):
    """Turn a value into JSON the UI can render. Containers keep their id so aliasing is visible."""
    t = type(v).__name__
    if v is None or isinstance(v, (bool, int, float, complex, str)):
        r = repr(v)
        return {"t": t, "r": r if len(r) < 300 else r[:300] + "…"}
    if isinstance(v, types.FunctionType):
        return {"t": "function", "r": f"{v.__name__}()"}
    if isinstance(v, type):
        return {"t": "class", "r": v.__name__}
    oid = id(v)
    if oid in seen or depth > 4:
        return {"t": t, "id": oid, "r": "…"}
    seen |= {oid}
    sub = lambda x: encode(x, seen, depth + 1)
    if isinstance(v, (list, tuple, set, frozenset)):
        return {"t": t, "id": oid, "items": [sub(x) for x in list(v)[:60]], "n": len(v)}
    if isinstance(v, dict):
        return {"t": t, "id": oid, "pairs": [[sub(k), sub(x)] for k, x in list(v.items())[:60]], "n": len(v)}
    if hasattr(v, "__dict__") and not isinstance(v, HIDDEN):
        return {"t": t, "id": oid, "attrs": {k: sub(x) for k, x in vars(v).items()}}
    r = repr(v)
    return {"t": t, "r": r if len(r) < 300 else r[:300] + "…"}


def frame_vars(names):
    vars_, funcs = {}, []
    for k, v in names.items():
        if k.startswith("__") or isinstance(v, types.ModuleType):
            continue
        if isinstance(v, (types.FunctionType, type)):
            funcs.append(encode(v))
        else:
            vars_[k] = encode(v)
    return {"vars": vars_, "funcs": funcs}


def is_function(co):
    """Real function frames only: no class bodies (no new locals), comprehensions or lambdas."""
    return co.co_flags & inspect.CO_NEWLOCALS and not co.co_name.startswith("<")


class StepLimit(Exception):
    pass


def trace(code, stdin):
    out = io.StringIO()
    feed = iter(stdin.splitlines())
    snaps = []
    state = {"unwinding": False, "exc_at": None}  # exc_at: snapshot count when an uncaught error started

    def fake_input(prompt=""):
        out.write(str(prompt))
        try:
            val = next(feed)
        except StopIteration:
            raise EOFError("EOF when reading a line (add more values in Program Input)") from None
        out.write(val + "\n")
        return val

    def frames(frame):
        stack, f = [], frame
        while f and f.f_code.co_filename == FILENAME:
            name, co = f.f_code.co_name, f.f_code
            if name == "<module>":
                stack.append({"name": "Global", "id": id(f), "line": f.f_lineno, "args": "", **frame_vars(f.f_globals)})
            elif is_function(co):
                args = ", ".join(short(encode(f.f_locals[a])) for a in co.co_varnames[: co.co_argcount] if a in f.f_locals and a != "self")
                stack.append({"name": name, "id": id(f), "line": f.f_lineno, "args": args, **frame_vars(f.f_locals)})
            f = f.f_back
        return stack[::-1]

    def tracer(frame, event, arg):
        name = frame.f_code.co_name
        if frame.f_code.co_filename != FILENAME or not (name == "<module>" or is_function(frame.f_code)):
            return None
        if event == "exception":
            if not state["unwinding"]:
                state.update(unwinding=True, exc_at=len(snaps))
            return tracer
        if event == "line":
            state["unwinding"] = False  # an except block is running, so the error was caught
        if event == "call" and name == "<module>":
            return tracer
        snap = {"line": frame.f_lineno, "event": event, "stack": frames(frame), "out": out.tell()}
        if event == "return":
            snap["ret"] = encode(arg)
        snaps.append(snap)
        if len(snaps) >= MAX_STEPS:
            raise StepLimit(f"Stopped after {MAX_STEPS} steps (possible infinite loop)")
        return tracer

    error = None
    builtins.input = fake_input
    sys.stdout = sys.stderr = out
    try:
        compiled = compile(code, FILENAME, "exec")
        sys.settrace(tracer)
        exec(compiled, {"__name__": "__main__", "__builtins__": builtins})
    except SyntaxError as e:
        error = {"line": e.lineno, "msg": f"SyntaxError: {e.msg}"}
    except BaseException as e:
        sys.settrace(None)
        tb, line = e.__traceback__, None
        while tb:
            if tb.tb_frame.f_code.co_filename == FILENAME:
                line = tb.tb_lineno
            tb = tb.tb_next
        error = {"line": line, "msg": str(e) if isinstance(e, StepLimit) else f"{type(e).__name__}: {e}"}
        if not isinstance(e, StepLimit) and state["exc_at"]:
            del snaps[state["exc_at"]:]  # drop the frames unwinding after the error
    finally:
        sys.settrace(None)
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__

    output = out.getvalue()
    steps = build_steps(snaps, code, output) if snaps else []
    if error and snaps:
        line = error["line"] or snaps[-1]["line"]
        steps.append({**snaps[-1], "line": line, "out": len(output), "error": error["msg"],
                      "explain": f"Line {line} stops the program with an error: `{error['msg']}`"})
    elif steps:
        steps[-1]["end"] = True
    for a, b in zip(steps, steps[1:]):
        a["next"] = b["line"]
    print(json.dumps({"steps": steps, "output": output, "error": error}))


if __name__ == "__main__":
    sys.path[0] = os.getcwd()  # user imports resolve from the workspace
    if sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3], sys.argv[4:])
    else:
        req = json.load(sys.stdin)
        trace(req["code"], req.get("stdin", ""))
