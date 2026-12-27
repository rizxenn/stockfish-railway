"""
Stockfish server (Railway) v2.

POST /analyse   {"fen": "...", "movetime": 1500, "multipv": 3, "stream": true}
  stream=true  -> NDJSON: satu baris JSON per pembaruan (depth naik), baris terakhir "final": true
  stream=false -> satu JSON final (juga untuk POST / dari klien lama)
GET  /health    -> status (tanpa autentikasi)

Fitur:
  - permintaan baru langsung menghentikan analisis lama (tidak antre)
  - MultiPV sampai 5 + WDL (peluang menang/seri/kalah) tiap langkah
  - cache hasil final per posisi
  - kunci API opsional: set variabel API_KEY, klien kirim header X-API-Key
Variabel opsional: STOCKFISH_PATH, THREADS, HASH_MB, API_KEY, PORT
"""
import hmac
import json
import os
import queue
import re
import subprocess
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SF = os.environ.get("STOCKFISH_PATH", "/usr/local/bin/stockfish")
THREADS = int(os.environ.get("THREADS", os.cpu_count() or 2))
HASH_MB = int(os.environ.get("HASH_MB", "256"))
API_KEY = os.environ.get("API_KEY", "")
MAX_MOVETIME = 30000
EMIT_INTERVAL = 0.06  # detik antar pembaruan stream


def normalize_fen(fen):
    """Ambil 6 bidang pertama; kembalikan None kalau tidak masuk akal (engine bisa crash pada FEN rusak)."""
    if not isinstance(fen, str):
        return None
    parts = fen.split()
    if len(parts) < 4:
        return None
    parts = parts[:6]
    while len(parts) < 6:
        parts.append("0" if len(parts) == 4 else "1")
    rows = parts[0].split("/")
    if len(rows) != 8:
        return None
    for r in rows:
        n = 0
        for ch in r:
            if ch.isdigit():
                n += int(ch)
            elif ch in "pnbrqkPNBRQK":
                n += 1
            else:
                return None
        if n != 8:
            return None
    if parts[0].count("K") != 1 or parts[0].count("k") != 1:
        return None
    if parts[1] not in ("w", "b"):
        return None
    if not re.fullmatch(r"-|[KQkqA-Ha-h]{1,4}", parts[2]):
        return None
    if not re.fullmatch(r"-|[a-h][36]", parts[3]):
        return None
    if not parts[4].isdigit() or not parts[5].isdigit():
        return None
    return " ".join(parts)


class Job:
    def __init__(self, fen, movetime, multipv):
        self.fen = fen
        self.movetime = movetime
        self.multipv = multipv
        self.lines = {}
        self.depth = 0
        self.q = queue.Queue()
        self.done = threading.Event()
        self.superseded = False
        self.best = None
        self._last_emit = 0.0

    def snapshot(self, final=False):
        lines = [self.lines[k] for k in sorted(self.lines)]
        return {
            "fen": self.fen, "depth": self.depth, "final": final, "bestmove": self.best,
            "superseded": self.superseded, "lines": lines,
        }

    def on_info(self, tokens):
        if "pv" not in tokens or "lowerbound" in tokens or "upperbound" in tokens:
            return
        try:
            depth = int(tokens[tokens.index("depth") + 1]) if "depth" in tokens else 0
            mpv = int(tokens[tokens.index("multipv") + 1]) if "multipv" in tokens else 1
            ln = {"rank": mpv, "depth": depth, "move": None, "cp": None, "mate": None, "wdl": None}
            if "score" in tokens:
                i = tokens.index("score")
                ln[tokens[i + 1]] = int(tokens[i + 2])
            if "wdl" in tokens:
                i = tokens.index("wdl")
                ln["wdl"] = [int(tokens[i + 1]), int(tokens[i + 2]), int(tokens[i + 3])]
            pv = tokens[tokens.index("pv") + 1:]
            ln["pv"] = pv[:8]
            ln["move"] = pv[0] if pv else None
        except (ValueError, IndexError):
            return
        if ln["move"] is None:
            return
        self.lines[mpv] = ln
        self.depth = max(self.depth, depth)
        now = time.time()
        if now - self._last_emit >= EMIT_INTERVAL:
            self._last_emit = now
            self.q.put(self.snapshot())

    def on_best(self, best):
        self.best = best if best and best not in ("(none)", "0000") else None
        if self.best and 1 not in self.lines:
            self.lines[1] = {"rank": 1, "depth": self.depth, "move": self.best, "cp": None, "mate": None,
                             "wdl": None, "pv": [self.best]}
        self.q.put(self.snapshot(final=True))
        self.done.set()


class Engine:
    def __init__(self):
        self.proc = None
        self.job = None
        self.multipv = 1
        self.name = ""
        self.switch = threading.Lock()
        self.ready = threading.Event()

    def start(self):
        self.proc = subprocess.Popen([SF], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.ready.clear()
        threading.Thread(target=self._read_loop, args=(self.proc,), daemon=True).start()
        self.send("uci")
        self.send("setoption name Threads value %d" % THREADS)
        self.send("setoption name Hash value %d" % HASH_MB)
        self.send("setoption name MultiPV value 1")
        self.send("setoption name UCI_ShowWDL value true")
        self.multipv = 1
        self.send("isready")
        self.ready.wait(20)

    def send(self, cmd):
        try:
            self.proc.stdin.write(cmd + "\n")
            self.proc.stdin.flush()
        except Exception:
            pass

    def _read_loop(self, proc):
        for line in proc.stdout:
            line = line.strip()
            if line == "readyok":
                self.ready.set()
            elif line.startswith("id name "):
                self.name = line[8:]
            elif line.startswith("info "):
                job = self.job
                if job is not None and not job.done.is_set():
                    job.on_info(line.split())
            elif line.startswith("bestmove"):
                job = self.job
                t = line.split()
                if job is not None and not job.done.is_set():
                    job.on_best(t[1] if len(t) > 1 else None)
        # proses berhenti: bebaskan job yang menunggu
        job = self.job
        if job is not None and not job.done.is_set():
            job.on_best(None)

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def submit(self, fen, movetime, multipv):
        with self.switch:
            if not self.alive():
                self.start()
            old = self.job
            if old is not None and not old.done.is_set():
                old.superseded = True
                self.send("stop")
                if not old.done.wait(3.0):       # engine macet: mulai ulang
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
                    old.on_best(None)
                    self.start()
            job = Job(fen, movetime, multipv)
            if multipv != self.multipv:
                self.send("setoption name MultiPV value %d" % multipv)
                self.multipv = multipv
            self.job = job
            self.send("position fen " + fen)
            self.send("go movetime %d" % movetime)
            return job

    def cancel(self, job):
        with self.switch:
            if self.job is job and not job.done.is_set():
                job.superseded = True
                self.send("stop")


class Cache:
    def __init__(self, size=2000):
        self.d = OrderedDict()
        self.size = size
        self.lock = threading.Lock()

    def get(self, key, movetime):
        with self.lock:
            v = self.d.get(key)
            if v and v["movetime"] >= movetime * 0.8:
                self.d.move_to_end(key)
                return v["snap"]
        return None

    def put(self, key, movetime, snap):
        with self.lock:
            self.d[key] = {"movetime": movetime, "snap": snap}
            self.d.move_to_end(key)
            while len(self.d) > self.size:
                self.d.popitem(last=False)


engine = Engine()
cache = Cache()


def legacy_view(snap):
    """Format lama: {bestmove, depth, cp|mate, wdl, pv} + lines baru."""
    out = {"bestmove": snap.get("bestmove"), "depth": snap.get("depth", 0), "lines": snap.get("lines", [])}
    if snap.get("lines"):
        top = snap["lines"][0]
        if top.get("cp") is not None:
            out["cp"] = top["cp"]
        if top.get("mate") is not None:
            out["mate"] = top["mate"]
        if top.get("wdl"):
            out["wdl"] = top["wdl"]
        out["pv"] = top.get("pv", [])
    return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply({"ok": True, "service": "stockfish", "engine": engine.name, "version": 2,
                    "auth": bool(API_KEY)})

    def authorized(self):
        if not API_KEY:
            return True
        return hmac.compare_digest(self.headers.get("X-API-Key", ""), API_KEY)

    def chunk(self, obj):
        data = (json.dumps(obj) + "\n").encode()
        self.wfile.write(("%x\r\n" % len(data)).encode() + data + b"\r\n")
        self.wfile.flush()

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self.reply({"error": "bad_json"}, 400)
        if not self.authorized():
            return self.reply({"error": "unauthorized"}, 401)
        fen = normalize_fen(body.get("fen"))
        if fen is None:
            return self.reply({"error": "invalid_fen"}, 400)
        try:
            movetime = max(100, min(int(body.get("movetime", 1500)), MAX_MOVETIME))
            multipv = max(1, min(int(body.get("multipv", 1)), 5))
        except Exception:
            return self.reply({"error": "bad_params"}, 400)
        stream = bool(body.get("stream", False))
        key = (fen, multipv)

        cached = cache.get(key, movetime)
        if cached is not None:
            snap = dict(cached, cached=True)
            if not stream:
                return self.reply(legacy_view(snap))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.chunk(snap)
            self.wfile.write(b"0\r\n\r\n")
            return

        job = engine.submit(fen, movetime, multipv)
        if not stream:
            job.done.wait(movetime / 1000.0 + 10)
            snap = job.snapshot(final=True)
            if not job.superseded and snap["bestmove"]:
                cache.put(key, movetime, snap)
            return self.reply(legacy_view(snap))

        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            deadline = time.time() + movetime / 1000.0 + 10
            while time.time() < deadline:
                try:
                    snap = job.q.get(timeout=0.5)
                except queue.Empty:
                    continue
                self.chunk(snap)
                if snap["final"]:
                    if not job.superseded and snap["bestmove"]:
                        cache.put(key, movetime, snap)
                    break
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            engine.cancel(job)       # klien putus (posisi berganti): hentikan analisis


class Server(ThreadingHTTPServer):
    daemon_threads = True


if __name__ == "__main__":
    engine.start()
    print("Stockfish siap:", engine.name, "threads", THREADS, "hash", HASH_MB, "auth", bool(API_KEY), flush=True)
    Server(("0.0.0.0", int(os.environ.get("PORT", 8080))), Handler).serve_forever()
