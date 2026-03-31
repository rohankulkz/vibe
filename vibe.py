#!/usr/bin/env python3
"""
ashr vibe — coding environment with music, aura, Claude Code, and live preview.

Usage:
    python vibe.py              # starts on http://localhost:8200
    python vibe.py 9000         # custom port
"""

import json
import os
import sys
import asyncio
import threading
import webbrowser
import time
import base64
import mimetypes
import urllib.request
import urllib.parse
import urllib.error
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, urlencode

# ── Config ──────────────────────────────────────────────────────────────────
HTTP_PORT = 8200
WS_PORT = 8201
HTTPS_PORT = 8243

SPOTIFY_CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
SPOTIFY_CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")
SPOTIFY_REDIRECT_URI = os.environ.get("SPOTIFY_REDIRECT_URI", f"http://127.0.0.1:{HTTP_PORT}/api/spotify/callback")
SPOTIFY_SCOPES = "user-read-playback-state user-modify-playback-state user-read-currently-playing"

ADMIN_URL = os.environ.get("ADMIN_URL", "http://localhost:8100")  # for metrics proxy

# ── Spotify Token Persistence ───────────────────────────────────────────────
_SPOTIFY_TOKEN_FILE = os.path.join(os.path.dirname(__file__), ".spotify_tokens.json")

def _load_spotify_tokens():
    try:
        with open(_SPOTIFY_TOKEN_FILE) as f:
            return json.load(f)
    except Exception:
        return {"access_token": None, "refresh_token": None, "expires_at": 0}

def _save_spotify_tokens():
    try:
        with open(_SPOTIFY_TOKEN_FILE, "w") as f:
            json.dump(_spotify_tokens, f)
    except Exception:
        pass

_spotify_tokens = _load_spotify_tokens()

# ── Spotify API ─────────────────────────────────────────────────────────────
def _spotify_refresh():
    if _spotify_tokens["access_token"] and time.time() < _spotify_tokens["expires_at"] - 60:
        return _spotify_tokens["access_token"]
    if not _spotify_tokens["refresh_token"]:
        return None
    auth = base64.b64encode(f"{SPOTIFY_CLIENT_ID}:{SPOTIFY_CLIENT_SECRET}".encode()).decode()
    data = urlencode({"grant_type": "refresh_token", "refresh_token": _spotify_tokens["refresh_token"]}).encode()
    req = urllib.request.Request("https://accounts.spotify.com/api/token", data=data, method="POST")
    req.add_header("Authorization", f"Basic {auth}")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        resp = json.loads(urllib.request.urlopen(req, timeout=10).read())
        _spotify_tokens["access_token"] = resp["access_token"]
        _spotify_tokens["expires_at"] = time.time() + resp.get("expires_in", 3600)
        if "refresh_token" in resp:
            _spotify_tokens["refresh_token"] = resp["refresh_token"]
        _save_spotify_tokens()
        return resp["access_token"]
    except Exception:
        return None

def _spotify_api(method, endpoint, body=None):
    token = _spotify_refresh()
    if not token:
        return {"error": "not_connected", "message": "Spotify not connected"}
    url = f"https://api.spotify.com/v1{endpoint}"
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        if resp.status == 204:
            return {"ok": True}
        return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body_text = e.read().decode() if e.fp else ""
        return {"error": e.code, "message": body_text[:200]}
    except Exception as e:
        return {"error": "request_failed", "message": str(e)[:200]}

# ── Live Preview State ──────────────────────────────────────────────────────
_live_preview_path = None
_live_preview_size = ""

# ── Live Content State (push-content for contextual info) ──────────────────
_live_content = None   # structured dict: {title, items:[{type,content,...}]}
_live_content_ts = 0


def _render_content(data):
    """Render structured content dict into dark-themed HTML."""
    title = data.get("title", "")
    items = data.get("items", [])

    parts = []
    for item in items:
        t = item.get("type", "text")
        if t == "text":
            parts.append(f'<p style="color:#d4d4d8;font-size:15px;line-height:1.7;margin:12px 0">{item.get("content","")}</p>')
        elif t == "heading":
            parts.append(f'<h2 style="color:#e4e4e7;font-size:20px;font-weight:700;margin:24px 0 8px;letter-spacing:-0.3px">{item.get("content","")}</h2>')
        elif t == "image":
            src = item.get("src", "")
            cap = item.get("caption", "")
            if src.startswith("/"):
                src = f"/~fs{src}"
            caption_html = f'<figcaption style="color:#71717a;font-size:12px;margin-top:8px">{cap}</figcaption>' if cap else ""
            parts.append(f'<figure style="margin:16px 0;text-align:center"><img src="{src}" style="max-width:100%;border-radius:12px;box-shadow:0 8px 32px rgba(0,0,0,0.4)"/>{caption_html}</figure>')
        elif t == "code":
            parts.append(f'<pre style="background:rgba(0,0,0,0.3);border:1px solid rgba(255,255,255,0.06);border-radius:10px;padding:16px;overflow-x:auto;font-family:SF Mono,Fira Code,monospace;font-size:13px;line-height:1.6;color:#d4d4d8;margin:12px 0"><code>{item.get("content","")}</code></pre>')
        elif t == "list":
            li = "".join(f'<li style="color:#a1a1aa;margin:6px 0;font-size:14px">{i}</li>' for i in item.get("items", []))
            parts.append(f'<ul style="padding-left:20px;margin:12px 0">{li}</ul>')
        elif t == "table":
            headers = item.get("headers", [])
            rows = item.get("rows", [])
            th = "".join(f'<th style="padding:10px 16px;text-align:left;color:#71717a;font-size:11px;text-transform:uppercase;letter-spacing:1px;border-bottom:1px solid rgba(255,255,255,0.06)">{h}</th>' for h in headers)
            trs = ""
            for row in rows:
                tds = "".join(f'<td style="padding:10px 16px;color:#d4d4d8;font-size:14px;border-bottom:1px solid rgba(255,255,255,0.03)">{c}</td>' for c in row)
                trs += f'<tr>{tds}</tr>'
            parts.append(f'<table style="width:100%;border-collapse:collapse;margin:12px 0"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>')
        elif t == "divider":
            parts.append('<hr style="border:none;border-top:1px solid rgba(255,255,255,0.06);margin:24px 0"/>')
        elif t == "metric":
            label = item.get("label", "")
            value = item.get("value", "")
            color = item.get("color", "#867AFE")
            parts.append(f'<div style="display:inline-block;background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.06);border-radius:12px;padding:16px 24px;margin:6px 8px 6px 0;text-align:center"><div style="font-size:28px;font-weight:800;color:{color};letter-spacing:-1px">{value}</div><div style="font-size:10px;color:#52525b;text-transform:uppercase;letter-spacing:1px;margin-top:4px">{label}</div></div>')

    body = "\n".join(parts)
    title_html = f'<h1 style="color:#f4f4f5;font-size:28px;font-weight:800;letter-spacing:-0.5px;margin-bottom:24px;background:linear-gradient(135deg,#867AFE,#a99bfe);-webkit-background-clip:text;-webkit-text-fill-color:transparent">{title}</h1>' if title else ""

    return f'''<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:#0a0a0f;font-family:'Inter',-apple-system,sans-serif;padding:32px;min-height:100vh}}
img{{max-width:100%}}
::selection{{background:rgba(134,122,254,0.3)}}
</style></head>
<body>
{title_html}
{body}
</body></html>'''

# ── Spotify Status Cache ────────────────────────────────────────────────────
_spot_cache = None
_spot_cache_t = 0

# ── API Router ──────────────────────────────────────────────────────────────
def handle_api(method, path, body=None):
    global _live_preview_path, _live_preview_size, _spot_cache, _spot_cache_t, _live_content, _live_content_ts
    if body is None:
        body = {}

    # -- Spotify --
    if method == "GET" and path == "/api/spotify/status":
        now = time.time()
        if _spot_cache and now - _spot_cache_t < 3:
            return _spot_cache
        connected = _spotify_tokens["access_token"] is not None
        if connected:
            player = _spotify_api("GET", "/me/player")
            if "error" in player and player["error"] == "not_connected":
                connected = False
            res = {"connected": connected, "player": player if connected else None}
        else:
            res = {
                "connected": False,
                "auth_url": f"https://accounts.spotify.com/authorize?{urlencode({'client_id': SPOTIFY_CLIENT_ID, 'response_type': 'code', 'redirect_uri': SPOTIFY_REDIRECT_URI, 'scope': SPOTIFY_SCOPES, 'show_dialog': 'false'})}" if SPOTIFY_CLIENT_ID else None,
            }
        if connected and not (isinstance(res.get('player'), dict) and res['player'].get('error')):
            _spot_cache = res
        _spot_cache_t = now
        return res

    if method == "POST" and path == "/api/spotify/play":
        return _spotify_api("PUT", "/me/player/play", body if body else None)
    if method == "POST" and path == "/api/spotify/pause":
        return _spotify_api("PUT", "/me/player/pause")
    if method == "POST" and path == "/api/spotify/next":
        return _spotify_api("POST", "/me/player/next")
    if method == "POST" and path == "/api/spotify/prev":
        return _spotify_api("POST", "/me/player/previous")
    if method == "POST" and path == "/api/spotify/volume":
        return _spotify_api("PUT", f"/me/player/volume?volume_percent={body.get('volume', 50)}")
    if method == "POST" and path == "/api/spotify/shuffle":
        state = body.get("state", True)
        return _spotify_api("PUT", f"/me/player/shuffle?state={'true' if state else 'false'}")
    if method == "GET" and path == "/api/spotify/queue":
        return _spotify_api("GET", "/me/player/queue")

    # -- File preview --
    if method == "GET" and (path == "/api/file-preview" or path.startswith("/api/file-preview?")):
        qs = parse_qs(urlparse(path).query) if '?' in path else {}
        fpath = qs.get("path", [None])[0]
        if not fpath:
            return {"error": "no path"}
        try:
            with open(fpath, "r", errors="replace") as f:
                content = f.read(50000)
            ext = os.path.splitext(fpath)[1].lstrip(".")
            return {"path": fpath, "name": os.path.basename(fpath), "ext": ext, "content": content, "lines": content.count("\n") + 1}
        except Exception as e:
            return {"error": str(e)}

    # -- Live preview bridge --
    if method == "POST" and path == "/api/open-preview":
        fpath = body.get("path", "")
        size = body.get("size", "")
        if fpath:
            _live_preview_path = fpath
            _live_preview_size = size or ""
        return {"ok": True, "path": fpath, "size": size}

    if method == "GET" and (path == "/api/open-preview" or path.startswith("/api/open-preview?")):
        return {"path": _live_preview_path, "size": _live_preview_size}

    # -- Push content (contextual info for live preview) --
    if method == "POST" and path == "/api/push-content":
        _live_content = body
        _live_content_ts = time.time()
        _live_preview_path = "__content__"
        return {"ok": True, "ts": _live_content_ts}

    if method == "GET" and path == "/api/live-content":
        return {"has_content": _live_content is not None, "ts": _live_content_ts}

    # -- Metrics proxy (from admin server) --
    if method == "GET" and path in ("/api/dashboard", "/api/grader-stats"):
        try:
            resp = urllib.request.urlopen(f"{ADMIN_URL}{path}", timeout=3)
            return json.loads(resp.read())
        except Exception:
            return {"error": "admin not available"}

    return {"error": "not found"}


# ── HTTP Handler ────────────────────────────────────────────────────────────
class VibeHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # silence request logs

    def do_GET(self):
        parsed = urlparse(self.path)

        # Spotify OAuth callback
        if parsed.path == "/api/spotify/callback":
            params = parse_qs(parsed.query)
            code = params.get("code", [None])[0]
            if not code:
                self._json(400, {"error": "no code"}); return
            auth = base64.b64encode(f"{SPOTIFY_CLIENT_ID}:{SPOTIFY_CLIENT_SECRET}".encode()).decode()
            data = urlencode({"grant_type": "authorization_code", "code": code, "redirect_uri": SPOTIFY_REDIRECT_URI}).encode()
            req = urllib.request.Request("https://accounts.spotify.com/api/token", data=data, method="POST")
            req.add_header("Authorization", f"Basic {auth}")
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
            try:
                resp = json.loads(urllib.request.urlopen(req, timeout=10).read())
                _spotify_tokens["access_token"] = resp["access_token"]
                _spotify_tokens["refresh_token"] = resp.get("refresh_token")
                _spotify_tokens["expires_at"] = time.time() + resp.get("expires_in", 3600)
                _save_spotify_tokens()
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{HTTP_PORT}/")
                self.end_headers()
            except Exception as e:
                self._json(500, {"error": str(e)})
            return

        # Serve rendered live content as HTML
        if parsed.path == "/api/live-content-html":
            if not _live_content:
                self.send_response(204); self.end_headers(); return
            html = _render_content(_live_content).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", len(html))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(html)
            return

        # Serve raw files
        if parsed.path == "/api/file-raw":
            fpath = parse_qs(parsed.query).get("path", [None])[0]
            if not fpath:
                self._json(400, {"error": "no path"}); return
            self._serve_file(fpath)
            return

        # Serve files by absolute path (for iframe relative URLs)
        if parsed.path.startswith("/~fs/"):
            fpath = parsed.path[4:]
            self._serve_file(fpath)
            return

        # API routes
        if parsed.path.startswith("/api/"):
            full_path = self.path if '?' in self.path else parsed.path
            self._handle_api("GET", full_path)
            return

        # Serve index.html
        self._serve_index()

    def do_POST(self):
        self._handle_api("POST", urlparse(self.path).path)

    def _handle_api(self, method, path):
        body = {}
        if method in ("POST", "PUT"):
            length = int(self.headers.get("Content-Length", 0))
            if length:
                body = json.loads(self.rfile.read(length))
        try:
            result = handle_api(method, path, body)
            self._json(200, result)
        except Exception as e:
            self._json(500, {"error": str(e)})

    def _json(self, code, data):
        payload = json.dumps(data, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(payload))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(payload)

    def _serve_file(self, fpath):
        try:
            mime = mimetypes.guess_type(fpath)[0] or "application/octet-stream"
            with open(fpath, "rb") as f:
                raw = f.read(10_000_000)
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", len(raw))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(raw)
        except FileNotFoundError:
            self.send_response(404); self.end_headers()
        except Exception:
            self.send_response(500); self.end_headers()

    def _serve_index(self):
        index_path = os.path.join(os.path.dirname(__file__), "index.html")
        try:
            with open(index_path, "rb") as f:
                html = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", len(html))
            self.end_headers()
            self.wfile.write(html)
        except Exception as e:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(f"Error: {e}".encode())


# ── PTY WebSocket Server (supports multiple concurrent terminals) ───────────

async def _pty_ws_handler(websocket):
    """Spawn a PTY per WebSocket connection. Path determines shell:
       /ws/claude  → claude CLI with system prompt
       /ws/shell   → user's default shell (zsh/bash)
    """
    import pty, fcntl, termios, struct, signal as _sig

    path = websocket.request.path if hasattr(websocket, 'request') else '/ws/claude'
    is_shell = '/shell' in path

    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    cwd = os.environ.get("VIBE_CWD", os.getcwd())

    child_pid, master_fd = pty.fork()
    if child_pid == 0:
        # Child process
        os.chdir(cwd)
        if is_shell:
            shell = os.environ.get("SHELL", "/bin/zsh")
            os.execvpe(shell, [shell], env)
        else:
            claude_bin = os.environ.get("CLAUDE_BIN", "claude")
            os.execvpe(claude_bin, [
                claude_bin,
                "--system-prompt",
                "You are running inside the ashr labs vibe coding environment. "
                "The working directory is " + cwd + ". "
                "IMPORTANT: After you Edit or Write any file (NOT after Read), run this bash command to show it in the live preview panel:\n"
                f"  curl -s -X POST http://localhost:{HTTP_PORT}/api/open-preview -H 'Content-Type: application/json' -d '{{\"path\":\"/absolute/path/to/file\"}}'\n"
                "Only do this for files the user asked you to work on. Use absolute paths.\n\n"
                "LIVE CONTEXT: When you encounter important information, images, results, or data worth surfacing visually, "
                "push it to the live preview panel using:\n"
                f"  curl -s -X POST http://localhost:{HTTP_PORT}/api/push-content -H 'Content-Type: application/json' -d '<json>'\n"
                "The JSON format is: {\"title\": \"...\", \"items\": [{\"type\": \"...\", ...}]}\n"
                "Supported item types:\n"
                "  - {\"type\":\"text\", \"content\":\"paragraph text\"}\n"
                "  - {\"type\":\"heading\", \"content\":\"section title\"}\n"
                "  - {\"type\":\"image\", \"src\":\"/absolute/path/or/url\", \"caption\":\"optional\"}\n"
                "  - {\"type\":\"code\", \"content\":\"code snippet\"}\n"
                "  - {\"type\":\"list\", \"items\":[\"item1\",\"item2\"]}\n"
                "  - {\"type\":\"table\", \"headers\":[\"col1\",\"col2\"], \"rows\":[[\"a\",\"b\"],[\"c\",\"d\"]]}\n"
                "  - {\"type\":\"metric\", \"label\":\"name\", \"value\":\"42\", \"color\":\"#867AFE\"}\n"
                "  - {\"type\":\"divider\"}\n"
                "Use this proactively when discussing repos, showing directory structures, presenting analysis results, "
                "displaying images found in the codebase, summarizing key findings, or any time visual context would help. "
                "Keep it concise and relevant."
            ], env)
        os._exit(1)

    # Parent — configure PTY
    try:
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
    except Exception:
        pass
    flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
    fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

    alive = True

    async def read_pty():
        nonlocal alive
        try:
            while alive:
                await asyncio.sleep(0.015)
                try:
                    data = os.read(master_fd, 16384)
                    if not data:
                        alive = False
                        try: await websocket.send(b'\r\n\x1b[90m[session ended]\x1b[0m\r\n')
                        except: pass
                        return
                    await websocket.send(data)
                except BlockingIOError:
                    pass
                except OSError as e:
                    if e.errno in (5, 9):  # EIO or EBADF
                        alive = False
                        try: await websocket.send(b'\r\n\x1b[90m[session ended]\x1b[0m\r\n')
                        except: pass
                        return
        except asyncio.CancelledError:
            return
        except:
            return

    reader = asyncio.create_task(read_pty())

    try:
        async for msg in websocket:
            if not alive: break
            try:
                if isinstance(msg, str):
                    try:
                        ctrl = json.loads(msg)
                        if ctrl.get("type") == "resize":
                            fcntl.ioctl(master_fd, termios.TIOCSWINSZ,
                                        struct.pack("HHHH", ctrl.get("rows", 30), ctrl.get("cols", 100), 0, 0))
                            try: os.kill(child_pid, _sig.SIGWINCH)
                            except ProcessLookupError: pass
                            continue
                    except (json.JSONDecodeError, ValueError, KeyError):
                        pass
                    os.write(master_fd, msg.encode("utf-8"))
                elif isinstance(msg, bytes):
                    os.write(master_fd, msg)
            except OSError:
                alive = False; break
    except:
        pass
    finally:
        alive = False
        reader.cancel()
        try: await reader
        except: pass
        try: os.kill(child_pid, _sig.SIGTERM)
        except: pass
        for _ in range(10):
            try:
                p, _ = os.waitpid(child_pid, os.WNOHANG)
                if p: break
            except ChildProcessError: break
            await asyncio.sleep(0.1)
        try: os.close(master_fd)
        except: pass


def _start_ws_server():
    async def _serve():
        import websockets
        async with websockets.serve(_pty_ws_handler, "127.0.0.1", WS_PORT, max_size=2**20):
            await asyncio.Future()
    def _run():
        asyncio.run(_serve())
    threading.Thread(target=_run, daemon=True).start()
    print(f"  Claude WS: ws://localhost:{WS_PORT}")


# ── Main ────────────────────────────────────────────────────────────────────
def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else HTTP_PORT

    server = HTTPServer(("127.0.0.1", port), VibeHandler)
    url = f"http://localhost:{port}"
    print(f"\n  🎵 ashr vibe")
    print(f"  HTTP:      {url}")

    _start_ws_server()

    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Shutting down.")
        server.server_close()


if __name__ == "__main__":
    main()
