"""Misbehaving Webex mock. The bearer token selects the failure mode.
GET /_stats returns request counts per mode; GET /_reset clears them."""
import json, sys, time, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9998
BASE = "http://127.0.0.1:%d/v1" % PORT
COUNTS = {}
LOCK = threading.Lock()

def people(n, start=0):
    return [{"id": "p%05d" % i, "displayName": "P%05d" % i, "email": "p%05d@x.example" % i,
             "state": "joined"} for i in range(start, start + n)]

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def raw(self, code, body, headers=None, ctype="application/json"):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        for k, v in (headers or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def j(self, code, obj, headers=None): self.raw(code, json.dumps(obj), headers)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == "/_stats": return self.j(200, COUNTS)
        if u.path == "/_reset":
            COUNTS.clear(); return self.j(200, {})
        mode = (self.headers.get("Authorization") or "").replace("Bearer ", "")
        with LOCK: COUNTS[mode] = COUNTS.get(mode, 0) + 1
        cur = int(q.get("cursor", 0))
        nxt = lambda c: {"Link": '<%s%s?%s>; rel="next"' % (BASE, u.path[3:], urllib.parse.urlencode(dict(q, cursor=str(c))))}
        if mode == "ok": return self.j(200, {"items": people(10)})
        if mode == "always500": return self.j(500, {"message": "boom"})
        if mode == "always503": return self.j(503, {"message": "unavailable"})
        if mode == "always429_short": return self.j(429, {"message": "slow"}, {"Retry-After": "1"})
        if mode == "always429_long": return self.j(429, {"message": "slow"}, {"Retry-After": "120"})
        if mode == "429_noheader": return self.j(429, {"message": "slow"})
        if mode == "401": return self.j(401, {"message": "bad token"})
        if mode == "404": return self.j(404, {"message": "nope"})
        if mode == "selfloop": return self.j(200, {"items": people(100)}, nxt(0))
        if mode == "cycle": return self.j(200, {"items": people(100, cur)}, nxt(100 if cur == 0 else 0))
        if mode == "infinite": return self.j(200, {"items": people(100, cur)}, nxt(cur + 100))
        if mode == "offhost": return self.j(200, {"items": people(100)}, {"Link": '<https://evil.example/v1/x>; rel="next"'})
        if mode == "badjson": return self.raw(200, "{not json")
        if mode == "html200": return self.raw(200, "<html>Sign in to proxy</html>", ctype="text/html")
        if mode == "jsonlist": return self.raw(200, "[1,2,3]")
        if mode == "hang":
            time.sleep(120); return self.j(200, {"items": []})
        if mode == "trickle":
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "100000"); self.end_headers()
            try:
                for _ in range(100000):
                    self.wfile.write(b" "); self.wfile.flush(); time.sleep(0.5)
            except Exception:
                pass
            return
        if mode == "flaky_then_ok":  # 2 failures then success
            if COUNTS[mode] <= 2: return self.j(503, {"message": "blip"})
            return self.j(200, {"items": people(5)})
        return self.j(400, {"message": "unknown mode"})

if __name__ == "__main__":
    s = ThreadingHTTPServer(("127.0.0.1", PORT), H); s.daemon_threads = True; s.serve_forever()
