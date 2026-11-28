"""Offline Python IDE with an execution visualizer. Run: python app.py"""
import asyncio
import base64
import json
import os
import sys
import tempfile
import webbrowser
from pathlib import Path

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pyflakes.api import check
from pyflakes.reporter import Reporter

try:
    import websockets  # noqa: F401 — uvicorn needs it for the Run terminal (/ws/run)
except ImportError:
    sys.exit("Run needs WebSocket support. Install it with:  python -m pip install websockets")

ROOT = Path(__file__).parent
WORKSPACE = ROOT / "workspace"
WORKSPACE.mkdir(exist_ok=True)
ENGINE = str(ROOT / "engine.py")
ENV = {**os.environ, "MPLBACKEND": "Agg", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
PORT = 8765

app = FastAPI()
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
app.mount("/cm", StaticFiles(directory=ROOT / "node_modules" / "codemirror"), name="cm")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


async def spawn(*args, stdin=None):
    return await asyncio.create_subprocess_exec(
        sys.executable, ENGINE, *args, cwd=WORKSPACE, env=ENV,
        stdin=stdin, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)


@app.websocket("/ws/run")
async def run(ws: WebSocket):
    await ws.accept()
    req = await ws.receive_json()
    (WORKSPACE / "main.py").write_text(req["code"], encoding="utf-8")
    plot_dir = tempfile.mkdtemp()
    proc = await spawn("run", "main.py", plot_dir, *req.get("args", "").split(), stdin=asyncio.subprocess.PIPE)

    async def pump(stream, kind):
        while chunk := await stream.read(4096):
            await ws.send_json({"type": kind, "data": chunk.decode("utf-8", "replace")})

    async def listen():
        try:
            while True:
                msg = await ws.receive_json()
                if msg["type"] == "stdin":
                    proc.stdin.write(msg["data"].encode())
                    await proc.stdin.drain()
                elif msg["type"] == "kill":
                    proc.kill()
        except (WebSocketDisconnect, ConnectionError):
            proc.kill()

    listener = asyncio.create_task(listen())
    await asyncio.gather(pump(proc.stdout, "out"), pump(proc.stderr, "err"))
    code = await proc.wait()
    listener.cancel()
    plots = [base64.b64encode(p.read_bytes()).decode() for p in sorted(Path(plot_dir).glob("*.png"))]
    try:
        await ws.send_json({"type": "exit", "code": code, "plots": plots})
        await ws.close()
    except (WebSocketDisconnect, RuntimeError):
        pass


@app.post("/api/visualize")
async def visualize(req: dict):
    proc = await spawn("trace", stdin=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(json.dumps(req).encode()), timeout=15)
    except asyncio.TimeoutError:
        proc.kill()
        return {"steps": [], "output": "", "error": {"line": None, "msg": "Timed out after 15 s"}}
    return json.loads(out) if out else {"steps": [], "output": "", "error": {"line": None, "msg": err.decode()}}


class Collector(Reporter):
    def __init__(self):
        self.items = []

    def syntaxError(self, filename, msg, lineno, offset, text):
        self.items.append({"line": lineno, "msg": f"SyntaxError: {msg}", "level": "error"})

    def unexpectedError(self, filename, msg):
        self.items.append({"line": 1, "msg": msg, "level": "error"})

    def flake(self, m):
        self.items.append({"line": m.lineno, "msg": m.message % m.message_args, "level": "warning"})


@app.post("/api/check")
def lint(req: dict):
    rep = Collector()
    check(req["code"], "main.py", rep)
    return rep.items


@app.post("/api/pip")
async def pip_install(req: dict):
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pip", "install", *req["packages"].split(),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await proc.communicate()
    return {"ok": proc.returncode == 0, "log": out.decode("utf-8", "replace")}


if __name__ == "__main__":
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
