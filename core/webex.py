"""
Webex REST client with hard safety limits (standard library only).

Every button click makes a small, bounded number of requests and always finishes,
whatever Webex sends back. The only write is `put_json`, used for one confirmed
action (sending breakout preassignments before a meeting).

The client holds the safety state (rate-limit pause, one-operation-at-a-time lock,
per-action deadline). The token is passed in with every call and never stored.
"""

import json
import math
import platform
import re
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import VERSION

MAX_ATTEMPTS = 3          # per request: 1 try + at most 2 retries
MAX_RETRY_AFTER = 10      # seconds; if Webex asks us to wait longer, stop instead
REQUEST_TIMEOUT = 20      # seconds per HTTP request
ACTION_DEADLINE = 90      # seconds; hard stop for one button click, retries included
MAX_PAGES = 30            # 30 x 100 = 3,000 participants (meetings cap at 1,000)
PAGE_PAUSE = 0.25         # seconds between pages, to stay gentle on the API
MAX_BODY = 20 * 1024 * 1024


class WebexError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def build_ssl_context():
    """Trust the OS certificate store too (important on managed corporate Macs)."""
    ctx = ssl.create_default_context()
    if platform.system() == "Darwin":
        pem = []
        for keychain in ("/System/Library/Keychains/SystemRootCertificates.keychain",
                         "/Library/Keychains/System.keychain"):
            try:
                out = subprocess.run(["/usr/bin/security", "find-certificate", "-a", "-p", keychain],
                                     capture_output=True, text=True, timeout=15)
                if out.returncode == 0:
                    pem.append(out.stdout)
            except Exception:
                pass
        if pem:
            try:
                ctx.load_verify_locations(cadata="\n".join(pem))
            except Exception:
                pass
    return ctx


def friendly_error(status, body, tracking_id):
    detail = ""
    try:
        data = json.loads(body)
        detail = data.get("message") or ""
        errs = data.get("errors") or []
        if not detail and errs:
            detail = errs[0].get("description", "")
    except Exception:
        pass
    if status == 401:
        msg = ("Webex did not accept the access token. It may have expired "
               "(personal tokens last 12 hours) - copy a fresh one and connect again.")
    elif status == 403:
        msg = ("Webex refused the request. Only the meeting host (or a Webex admin) "
               "can do this for a meeting.")
    elif status == 404:
        msg = "Webex could not find that meeting."
    else:
        msg = "Webex returned an error (HTTP %s)." % status
    if detail:
        msg += " Details: " + detail
    if tracking_id:
        msg += " [TrackingID: %s]" % tracking_id
    return msg


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: they would send the token to wherever Webex (or a proxy) points."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Redirect refused", headers, fp)


def next_link(link_header):
    # Link: <https://webexapis.com/v1/...&cursor=abc>; rel="next"
    for part in (link_header or "").split(","):
        m = re.search(r'<([^>]+)>\s*;\s*rel="?next"?', part)
        if m:
            return m.group(1)
    return None


class WebexClient:
    def __init__(self, api_base="https://webexapis.com/v1", ssl_context=None):
        self.api_base = api_base.rstrip("/")
        self.ssl_context = ssl_context
        self.lock = threading.Lock()          # one Webex operation at a time
        self._paused_until = None             # set when Webex rate-limits us
        self._deadline = threading.local()
        self._cooldowns = {}                  # name -> monotonic time of last use
        self._opener = None
        self._opener_ctx = None

    def _open(self, req, timeout):
        if self._opener is None or self._opener_ctx is not self.ssl_context:
            handlers = [_NoRedirect()]
            if self.ssl_context is not None:
                handlers.append(urllib.request.HTTPSHandler(context=self.ssl_context))
            self._opener, self._opener_ctx = urllib.request.build_opener(*handlers), self.ssl_context
        return self._opener.open(req, timeout=timeout)

    def _read_body(self, resp, limit):
        chunks, size = [], 0
        while True:  # read in chunks so a slow trickle can't outlast the deadline
            chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(65536)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > limit:
                break
            self._check_time()
        return b"".join(chunks)[:limit]

    # ---- one operation at a time, with a deadline ------------------------
    def operation(self, cooldown_name=None, cooldown=0, what="this"):
        """Context manager: refuse if another operation runs or a cooldown applies."""
        client = self

        class _Op:
            def __enter__(self_):
                if not client.lock.acquire(blocking=False):
                    raise WebexError("The previous request is still running - please wait for it to finish.")
                try:
                    if cooldown_name:
                        last = client._cooldowns.get(cooldown_name)
                        since = (time.monotonic() - last) if last is not None else None
                        if since is not None and since < cooldown:
                            raise WebexError("Please wait %d more seconds before %s again."
                                             % (max(1, round(cooldown - since)), what))
                        client._cooldowns[cooldown_name] = time.monotonic()
                except Exception:
                    client.lock.release()
                    raise
                client._deadline.at = time.monotonic() + ACTION_DEADLINE
                return client

            def __exit__(self_, *exc):
                client._deadline.at = None
                client.lock.release()
                return False
        return _Op()

    def seconds_since(self, cooldown_name):
        last = self._cooldowns.get(cooldown_name)
        return None if last is None else time.monotonic() - last

    def _time_left(self):
        end = getattr(self._deadline, "at", None)
        return (end - time.monotonic()) if end else ACTION_DEADLINE

    def _check_time(self, needed=0.0):
        if self._time_left() < needed:
            raise WebexError("Stopped: Webex is responding slowly right now. Nothing was retried "
                             "further - wait a minute and try again.")

    # ---- requests ----------------------------------------------------------
    def _url(self, path_or_url, params=None):
        if path_or_url.startswith("http"):
            url = path_or_url
        else:
            url = self.api_base + path_or_url
            if params:
                url += "?" + urllib.parse.urlencode(params)
        if urllib.parse.urlparse(url).netloc != urllib.parse.urlparse(self.api_base).netloc:
            raise WebexError("Unexpected address returned by Webex; stopped.")
        return url

    def _request(self, token, method, url, body=None):
        pause = (self._paused_until - time.monotonic()) if self._paused_until is not None else 0
        if pause > 0:
            raise WebexError("Webex asked this app to slow down. Please try again in %d seconds."
                             % max(1, round(pause)), 429)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self._check_time()
            headers = {"Authorization": "Bearer " + token, "Accept": "application/json",
                       "User-Agent": "webex-breakout-session-manager/%s" % VERSION}
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            wait = None
            try:
                timeout = max(1.0, min(REQUEST_TIMEOUT, self._time_left()))
                with self._open(req, timeout) as resp:
                    link = resp.headers.get("Link", "") or ""
                    body = self._read_body(resp, MAX_BODY + 1)
                    if len(body) > MAX_BODY:
                        raise WebexError("Webex response was unexpectedly large; stopped.")
                    text = body.decode("utf-8", "replace")
                try:
                    parsed = json.loads(text) if text.strip() else {}
                except ValueError:
                    raise WebexError("Webex sent an unreadable response; stopped (no retry).")
                if not isinstance(parsed, dict) or not isinstance(parsed.get("items", []), list):
                    raise WebexError("Webex sent an unexpected response; stopped (no retry).")
                return parsed, next_link(link)
            except urllib.error.HTTPError as e:
                if 300 <= e.code < 400:
                    raise WebexError("Webex answered with a redirect, which this app doesn't follow; stopped.", e.code)
                try:
                    text = self._read_body(e, 16384).decode("utf-8", "replace")
                except WebexError:
                    raise
                except Exception:
                    text = ""
                tracking = e.headers.get("TrackingID", "") if e.headers else ""
                if e.code == 429 and attempt == MAX_ATTEMPTS:
                    self._paused_until = time.monotonic() + 60
                    raise WebexError("Webex is rate-limiting this app. Stopped; please try again in a minute.", 429)
                if e.code not in (429, 500, 502, 503, 504) or attempt == MAX_ATTEMPTS:
                    raise WebexError(friendly_error(e.code, text, tracking), e.code)
                wait = 2.0 * attempt
                if e.code == 429:
                    ra = (e.headers.get("Retry-After") if e.headers else None) or ""
                    try:
                        wait = float(ra)
                        wait = max(1.0, min(wait, 3600.0)) if math.isfinite(wait) else 3600.0
                    except ValueError:
                        wait = 5.0
                    if wait > MAX_RETRY_AFTER:
                        self._paused_until = time.monotonic() + min(wait, 3600)
                        raise WebexError("Webex asked this app to slow down (wait %d s). Stopped without "
                                         "retrying - please try again in a minute." % wait, 429)
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
                if attempt == MAX_ATTEMPTS:
                    reason = getattr(e, "reason", e)
                    raise WebexError("Could not reach Webex (%s). Check your network/VPN." % reason)
                wait = 2.0 * attempt
            self._check_time(wait)
            time.sleep(wait)
        raise WebexError("Webex request failed.")  # not reached

    def get(self, token, path_or_url, params=None):
        """GET one resource. Returns (json_body, next_page_url)."""
        return self._request(token, "GET", self._url(path_or_url, params))

    def get_all(self, token, path, params):
        """Follow pagination, with a hard page cap and loop detection."""
        items, seen = [], set()
        data, url = self.get(token, path, params)
        items.extend(data.get("items") or [])
        pages = 1
        while url:
            if url in seen:
                raise WebexError("Webex returned the same page twice; stopped to avoid a loop.")
            if pages >= MAX_PAGES:
                raise WebexError("Stopped after %d pages (%d records) - more than any Webex meeting "
                                 "should have." % (pages, len(items)))
            seen.add(url)
            time.sleep(PAGE_PAUSE)
            data, url = self.get(token, url)
            items.extend(data.get("items") or [])
            pages += 1
        return items

    def put_json(self, token, path, body):
        """PUT (idempotent: sending it twice gives the same result). Used only after the user confirms."""
        data, _ = self._request(token, "PUT", self._url(path), body)
        return data
