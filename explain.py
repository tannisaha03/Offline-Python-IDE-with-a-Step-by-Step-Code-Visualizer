"""Turns raw trace snapshots into visualizer steps with a plain-English sentence for each.

A step = "this line just ran, and here is the state afterwards". The sentence comes from the
AST of the line that ran plus the variable values before/after it. `backticks` mark code for the UI.
"""
import ast

OPS = {ast.Add: "sum", ast.Sub: "difference", ast.Mult: "product", ast.Div: "quotient",
       ast.FloorDiv: "floor division", ast.Mod: "remainder", ast.Pow: "power"}
AUG = {ast.Add: "increased by", ast.Sub: "decreased by", ast.Mult: "multiplied by", ast.Div: "divided by",
       ast.FloorDiv: "floor-divided by", ast.Mod: "taken modulo", ast.Pow: "raised to the power"}
BRACKETS = {"list": "[{}]", "tuple": "({})", "set": "{{{}}}"}


def short(v, limit=60):
    """Compact text for an encoded value (see engine.encode)."""
    if "id" not in v:
        s = v["r"]
    elif "items" in v:
        s = BRACKETS.get(v["t"], v["t"] + "({})").format(", ".join(short(x, 20) for x in v["items"]))
    elif "pairs" in v:
        s = "{" + ", ".join(f"{short(k, 15)}: {short(x, 15)}" for k, x in v["pairs"]) + "}"
    elif "attrs" in v:
        s = f"a {v['t']} object"
    else:
        s = "…"
    return s if len(s) <= limit else s[: limit - 1] + "…"


def code(node):
    return f"`{ast.unparse(node)}`"


def assigned(t, after):
    """Describe the new value of an assignment target."""
    if isinstance(t, ast.Name) and t.id in after:
        return f"`{t.id}` = `{short(after[t.id])}`"
    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name):
        attrs = after.get(t.value.id, {}).get("attrs", {})
        if t.attr in attrs:
            return f"`{ast.unparse(t)}` = `{short(attrs[t.attr])}`"
    if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in after:
        return f"`{t.value.id}` is now `{short(after[t.value.id])}`"
    if isinstance(t, (ast.Tuple, ast.List)):
        return ", ".join(dict.fromkeys(assigned(e, after) for e in t.elts))  # dedupe, keep order
    return f"`{ast.unparse(t)}` is updated"


def changes(before, after):
    items = [f"`{k}` is now `{short(v)}`" for k, v in after.items() if before.get(k) != v]
    return " and ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def describe(s, before, after, printed, next_line, source):
    """s: statement that just ran; before/after: vars of its frame; next_line: where that frame goes next."""
    inside = lambda body: bool(body) and body[0].lineno <= (next_line or 0) <= body[-1].end_lineno
    shown = " / ".join(printed.strip().splitlines())
    text = None

    if isinstance(s, (ast.Assign, ast.AnnAssign)) and s.value is not None:
        targets = s.targets if isinstance(s, ast.Assign) else [s.target]
        v, t = s.value, targets[0]
        if len(targets) == 1 and isinstance(t, ast.Name) and t.id in after:
            n, val = t.id, short(after[t.id])
            if isinstance(v, ast.Constant):
                text = f"`{val}` is assigned to `{n}`."
            elif isinstance(v, ast.BinOp) and type(v.op) in OPS:
                text = f"The {OPS[type(v.op)]} of {code(v.left)} and {code(v.right)} is `{val}`, which is stored in `{n}`."
            elif isinstance(v, ast.Name):
                same = "id" in after[n]
                text = (f"`{n}` now refers to the same {after[n]['t']} object as `{v.id}`, so a change through one name shows up in the other."
                        if same else f"`{n}` gets the value of `{v.id}` (`{val}`).")
            elif isinstance(v, (ast.List, ast.Tuple, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
                text = f"A new {after[n]['t']} `{val}` is created and assigned to `{n}`."
            elif isinstance(v, ast.Call):
                text = f"{code(v)} gives `{val}`, which is stored in `{n}`."
            else:
                text = f"{code(v)} is evaluated to `{val}` and stored in `{n}`."
        elif (isinstance(t, ast.Tuple) and isinstance(v, ast.Tuple) and len(t.elts) == 2
              and [ast.unparse(e) for e in t.elts] == [ast.unparse(e) for e in reversed(v.elts)]):
            text = f"{code(t.elts[0])} and {code(t.elts[1])} swap values: {assigned(t, after)}."
        elif len(targets) == 1 and isinstance(t, (ast.Tuple, ast.List)):
            text = f"{code(v)} is unpacked into {assigned(t, after)}."
        else:
            names = " = ".join(f"`{ast.unparse(x)}`" for x in targets)
            text = f"{names} is set to {code(v)} (" + "; ".join(assigned(x, after) for x in targets) + ")."

    elif isinstance(s, ast.AugAssign):
        if isinstance(s.target, ast.Name) and s.target.id in after:
            text = f"`{s.target.id}` is {AUG.get(type(s.op), 'updated with')} {code(s.value)} and is now `{short(after[s.target.id])}`."
        else:
            text = f"{assigned(s.target, after)}."

    elif isinstance(s, ast.Expr) and isinstance(s.value, ast.Call):
        f = s.value.func
        if isinstance(f, ast.Name) and f.id == "print":
            return f"`print` shows “{shown}” in the output." if shown else "`print` outputs an empty line."
        diff = changes(before, after)
        text = f"{code(s.value)} is called" + (f". {diff}." if diff else ".")

    elif isinstance(s, ast.If):
        if inside(s.body):
            text = f"Condition {code(s.test)} is True, so the if block runs."
        elif inside(s.orelse):
            text = f"Condition {code(s.test)} is False, so Python moves on to the elif/else part."
        else:
            text = f"Condition {code(s.test)} is False, so the block is skipped."

    elif isinstance(s, ast.While):
        text = (f"Condition {code(s.test)} is True, so the loop body runs."
                if inside(s.body) else f"Condition {code(s.test)} is False, so the loop stops.")

    elif isinstance(s, ast.For):
        text = (f"Next item from {code(s.iter)}: {assigned(s.target, after)}."
                if inside(s.body) else f"No items left in {code(s.iter)}, so the loop ends.")

    elif isinstance(s, ast.Try):
        text = "A `try` block starts. If a line inside it raises an error, Python runs the matching `except` part."
    elif isinstance(s, ast.FunctionDef):
        text = f"Function `{s.name}()` is defined. Its body runs only when it is called."
    elif isinstance(s, ast.ClassDef):
        text = f"Class `{s.name}` is defined. Calling `{s.name}(...)` creates a new object of this class."
    elif isinstance(s, (ast.Import, ast.ImportFrom)):
        text = "Module " + ", ".join(f"`{a.name}`" for a in s.names) + " is imported."
    elif isinstance(s, ast.Break):
        text = "`break` exits the loop immediately."
    elif isinstance(s, ast.Continue):
        text = "`continue` skips to the next loop iteration."
    elif isinstance(s, ast.Pass):
        text = "`pass` does nothing."
    else:
        diff = changes(before, after)
        text = f"`{source.strip()}` runs" + (f". {diff}." if diff else ".")

    return text + (f" Output: “{shown}”." if shown else "")


def build_steps(snaps, code_text, output):
    stmts, handlers, lines = {}, {}, code_text.splitlines()
    for node in ast.walk(ast.parse(code_text)):
        if isinstance(node, ast.stmt):
            stmts.setdefault(node.lineno, node)
        elif isinstance(node, ast.ExceptHandler):
            handlers[node.lineno] = f"except {ast.unparse(node.type)}" if node.type else "except"

    steps = []
    for p, c in zip(snaps, snaps[1:]):
        if p["event"] == "call":  # entering the body adds nothing; the call step already showed the new frame
            continue
        top = c["stack"][-1]
        prev = next((f for f in p["stack"] if f["id"] == top["id"]), None)
        line = p["line"] if c["event"] == "call" or not prev else prev["line"]
        stmt = stmts.get(line)
        if p["event"] == "return" and c["event"] == "line" and isinstance(stmt, ast.Expr) and c["out"] == p["out"]:
            continue  # back from a call whose result is unused: nothing new to say
        if c["event"] == "call":
            text = (f"A new `{top['vars']['self']['t']}` object is created and `__init__({top['args']})` runs to set it up."
                    if top["name"] == "__init__" and "self" in top["vars"]
                    else f"`{top['name']}({top['args']})` is called. Python starts running the function body with its own local variables.")
        elif line in handlers:
            text = f"`{handlers[line]}` catches the error, so the program keeps going."
        elif c["event"] == "line" and c["line"] in handlers:
            text = f"Line {line} raises an error, so Python jumps to `{handlers[c['line']]}`."
        else:
            finished = (f"`{top['name']}({top['args']})` finishes and returns `{short(c['ret'])}`."
                        if c["event"] == "return" and top["name"] != "Global" else "")
            if isinstance(stmt, ast.Return) and finished:
                text = finished
            else:
                text = describe(stmt, prev["vars"] if prev else {}, top["vars"], output[p["out"]:c["out"]],
                                c["line"], lines[line - 1] if line <= len(lines) else "")
                text += f" Then {finished}" if finished else ""
        steps.append({**c, "line": line, "explain": text})
    return steps
