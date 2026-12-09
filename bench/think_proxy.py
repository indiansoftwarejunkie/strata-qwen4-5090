"""Tiny pass-through proxy: injects chat_template_kwargs.enable_thinking and (optionally) strips reasoning from content.
usage: think_proxy.py PORT THINK(0|1) [nostop]
  nostop: drop the request's "stop" list. Needed for HumanEval-instruct: its stop sequences (
def, 
class, ...) are meant for base
  models and cut a chat reply off right after "Here is the completed function:", before any code (score 0)."""
import sys, json, http.server, urllib.request, socketserver
PORT, THINK = int(sys.argv[1]), sys.argv[2] == "1"
NOSTOP = len(sys.argv) > 3 and sys.argv[3] == "nostop"
import os
UP = os.environ.get("UPSTREAM", "http://127.0.0.1:30000")
class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    def log_message(self, *a): pass
    def _go(self, body=None):
        if body is not None:
            try:
                j = json.loads(body); j.setdefault("chat_template_kwargs", {})["enable_thinking"] = THINK
                if NOSTOP: j.pop("stop", None)
                body = json.dumps(j).encode()
            except Exception: pass
        h = {"Content-Type": "application/json"}
        if self.headers.get("Authorization"): h["Authorization"] = self.headers["Authorization"]
        req = urllib.request.Request(UP + self.path, body, h, method=self.command)
        try:
            with urllib.request.urlopen(req, timeout=7200) as r:
                data = r.read(); self.send_response(r.status); self.send_header("Content-Type", r.headers.get("Content-Type", "application/json"))
        except urllib.error.HTTPError as e:
            data = e.read(); self.send_response(e.code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self): self._go()
    def do_POST(self): self._go(self.rfile.read(int(self.headers.get("Content-Length", 0))))
class S(socketserver.ThreadingMixIn, http.server.HTTPServer): daemon_threads = True
S(("127.0.0.1", PORT), H).serve_forever()
