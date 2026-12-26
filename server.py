import json, os, subprocess, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SF = os.environ.get("STOCKFISH_PATH", "/usr/local/bin/stockfish")
lock = threading.Lock()
proc = None

def engine():
    global proc
    if proc is None or proc.poll() is not None:
        proc = subprocess.Popen([SF], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        send("uci"); send(f"setoption name Threads value {os.cpu_count() or 4}")
        send("setoption name Hash value 512"); send("setoption name MultiPV value 1")
        send("setoption name UCI_ShowWDL value true"); send("isready")
        read_until("readyok")
    return proc

def send(c): proc.stdin.write(c + "\n"); proc.stdin.flush()
def read_until(prefix):
    lines = []
    while True:
        line = proc.stdout.readline()
        if not line: break
        lines.append(line.strip())
        if line.startswith(prefix): break
    return lines

def analyse(fen, movetime):
    with lock:
        engine(); send(f"position fen {fen}"); send(f"go movetime {movetime}")
        best, info = None, {}
        for line in read_until("bestmove"):
            t = line.split()
            if line.startswith("info ") and "pv" in t:
                info = {"depth": int(t[t.index("depth")+1]) if "depth" in t else 0}
                if "score" in t:
                    i = t.index("score"); info[t[i+1]] = int(t[i+2])
                if "wdl" in t:
                    i = t.index("wdl"); info["wdl"] = [int(t[i+1]), int(t[i+2]), int(t[i+3])]
                info["pv"] = t[t.index("pv")+1:]
            if line.startswith("bestmove"): best = t[1] if len(t) > 1 else None
        return {"bestmove": best, **info}

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.reply({"ok": True, "service": "stockfish"})
    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            fen = body["fen"]; movetime = max(100, min(int(body.get("movetime", 3000)), 30000))
            self.reply(analyse(fen, movetime))
        except Exception as e:
            self.reply({"error": str(e)}, 400)
    def reply(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def log_message(self, *a): pass

if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), H).serve_forever()
