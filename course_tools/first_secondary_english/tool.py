#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Qureo course solver — أولى ثانوي — برمجة English.

Track: js-en -> javascript_en
Answer file: answers/first_secondary_english.json (42 chapters)

Usage:
  python tool.py --track js-en --id STUDENT_ID --pass STUDENT_PASSWORD --dry
  python tool.py --track js-en --id STUDENT_ID --pass STUDENT_PASSWORD

For browser CDP mode, install the optional websocket-client package.
"""

import argparse
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.environ.get("QUREO_BASE", "https://me-tp.qureo.education")
PORTAL = os.environ.get("QUREO_PORTAL", "https://me-portal.qureo.education")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

PROJECT_ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
ANSWER_ROOT = os.path.join(PROJECT_ROOT, "answers")
COURSE_FOLDER = os.path.basename(HERE)
TRACKS_BY_FOLDER = {
    "first_secondary_arabic": {"js": ("javascript_ar", "first_secondary_arabic.json")},
    "first_secondary_english": {"js-en": ("javascript_en", "first_secondary_english.json")},
    "second_secondary_arabic": {"js": ("javascript_ar", "second_secondary_javascript.json")},
    "second_secondary_python": {"python": ("python_short_ar", "second_secondary_python.json")},
}
TRACKS = {
    key: (content, os.path.join(ANSWER_ROOT, filename))
    for key, (content, filename) in TRACKS_BY_FOLDER.get(COURSE_FOLDER, {}).items()
}
AVAILABLE = {key: value for key, value in TRACKS.items() if os.path.isfile(value[1])}


# ------------------------------------------------------------------ transports

class Http:
    name = "http"

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, url, method="GET", body=None, timeout=40):
        data = None
        h = {"User-Agent": UA, "Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with self.op.open(req, timeout=timeout) as r:
                return r.getcode(), r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except Exception as e:
            return 0, str(e)


class Cdp:
    name = "cdp"

    def __init__(self, url_file):
        import websocket
        self.ws = websocket.create_connection(open(url_file).read().strip(),
                                              timeout=180, max_size=32 * 1024 * 1024)
        self.i = 0

    def _eval(self, js, t=90):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": "Runtime.evaluate",
                                 "params": {"expression": js, "returnByValue": True,
                                            "awaitPromise": True, "userGesture": True}}))
        end = time.time() + t
        while time.time() < end:
            try:
                self.ws.settimeout(max(0.3, end - time.time()))
                m = json.loads(self.ws.recv())
            except Exception:
                return 0, "timeout"
            if m.get("id") == self.i:
                r = m.get("result", {})
                if "exceptionDetails" in r:
                    return 0, json.dumps(r["exceptionDetails"])[:150]
                return 200, r.get("result", {}).get("value")

    def call(self, url, method="GET", body=None, timeout=90):
        b = "undefined" if body is None else "JSON.stringify(" + json.dumps(body) + ")"
        js = ("(async()=>{try{const r=await fetch(%s,{method:%s,credentials:'include',"
              "headers:{'Content-Type':'application/json'},body:%s});"
              "return r.status+'|'+(await r.text());}catch(e){return '0|'+e.message;}})()"
              % (json.dumps(url), json.dumps(method), b))
        code, txt = self._eval(js, timeout)
        if isinstance(txt, str) and "|" in txt:
            c, rest = txt.split("|", 1)
            try:
                return int(c), rest
            except ValueError:
                return 0, rest
        return code, str(txt)


class Blocked(Exception):
    pass


# ---------------------------------------------------------------------- solver

def login(t, sid, pwd):
    code, txt = t.call(PORTAL + "/oauth2/password-login", "POST",
                       {"student_id": sid, "password": pwd})
    if code == 403 or "<!DOCTYPE HTML" in txt:
        raise Blocked("HTTP 403 (this IP is not accepted by the platform)")
    if code not in (200, 201, 204):
        return False, "login rejected (HTTP %s)" % code
    return True, ""


def course_chapters(t, course):
    code, txt = t.call(BASE + "/api/study/students/courses")
    if code != 200:
        return [], "cannot read courses (HTTP %s)" % code
    try:
        courses = json.loads(txt)
    except Exception:
        return [], "bad courses payload"
    if not any(c.get("id") == course for c in courses):
        # the course list only reflects the session's active course, so this is
        # a hint, not a hard stop: the API still serves the other course
        print("note: active course is %s; trying %s anyway"
              % (", ".join(c.get("id", "?") for c in courses) or "?", course))
    code, txt = t.call(BASE + "/api/study/courses/%s" % course)
    secs = []
    if code == 200:
        d = json.loads(txt)
        if d.get("basic_section"):
            secs.append(d["basic_section"]["id"])
    out = []
    for s in secs:
        code, txt = t.call(BASE + "/api/study/sections/%s" % s)
        if code == 200:
            out += [c["id"] for c in json.loads(txt).get("chapters", [])]
    return out, ""


def dia_of(st):
    for k in ("diamond", "diamonds", "diamond_count", "gems", "gem"):
        v = st.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return int(v)
        if isinstance(v, str) and v.strip().isdigit():
            return int(v.strip())
    return None


def ch_state(t, ch):
    code, txt = t.call(BASE + "/api/study/students/chapters/%s" % ch)
    if code != 200:
        return code, {}
    try:
        return 200, json.loads(txt)
    except Exception:
        return 200, {}


def solve_chapter(t, ch, answers, force=False):
    code, _ = ch_state(t, ch)
    if code != 200:
        t.call(BASE + "/api/study/students/lectures/%s" % (int(ch) * 1000 + 10), "PUT", {})
        code, _ = ch_state(t, ch)
        if code != 200:
            st, _ = t.call(BASE + "/api/study/students/chapters/%s/test" % ch, "PUT")
            code, _ = ch_state(t, ch)
            if code != 200:
                if st in (403, 404, 423):
                    return False, ("chapter locked (HTTP %s) - the chapter before it "
                                   "is not done yet" % st)
                return False, "chapter not open (HTTP %s)" % st
    _, st = ch_state(t, ch)
    if st.get("completed_at") and not force:
        return True, "already completed (diamond %s)" % dia_of(st)

    code, txt = t.call(BASE + "/api/study/chapters/%s" % ch)
    lids = []
    if code == 200:
        try:
            lids = [l["id"] for l in json.loads(txt).get("lectures", [])]
        except Exception:
            pass
    for lid in lids:
        t.call(BASE + "/api/study/students/lectures/%s" % lid, "PUT", {})
        t.call(BASE + "/api/study/students/lectures/%s/complete" % lid, "PUT", {})

    t.call(BASE + "/api/study/students/chapters/%s/test" % ch, "PUT")

    for qid, typ, ans in answers:
        tail = "choice" if typ == "choice" else "description"
        body = {"choice_id": int(ans)} if typ == "choice" else {"answer_code": ans}
        c1, _ = t.call(BASE + "/api/study/students/test-questions/%s/answer/%s" % (qid, tail),
                       "PUT", body)
        if c1 == 404:
            t.call(BASE + "/api/study/students/review-questions/%s/answer/%s" % (qid, tail),
                   "PUT", body)
        elif c1 not in (200, 400):
            return False, "answer %s -> HTTP %s" % (qid, c1)

    _, st = ch_state(t, ch)
    if not st.get("completed_at"):
        return False, "chapter did not close"
    return True, "diamond %s" % dia_of(st)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--track", default=None, choices=sorted(AVAILABLE) or None)
    ap.add_argument("--id", required=True)
    ap.add_argument("--pass", dest="pwd", required=True)
    ap.add_argument("--only", default="", help="comma separated chapter ids")
    ap.add_argument("--dry", action="store_true", help="list chapters and their state")
    ap.add_argument("--force", action="store_true", help="retake completed chapters")
    ap.add_argument("--cdp", default="", help="drive an authenticated browser tab")
    a = ap.parse_args()

    track = a.track
    if track is None:
        if len(AVAILABLE) == 1:
            track = list(AVAILABLE)[0]
        else:
            sys.exit("choose a track: %s" % ", ".join(sorted(AVAILABLE)))
    a.track = track
    course, ans_file = AVAILABLE[track]
    path = ans_file
    if not os.path.exists(path):
        sys.exit("missing %s" % path)
    raw = json.load(open(path, encoding="utf-8"))
    empty = [q for q, v in raw.items() if v["t"] == "code" and not (v["a"] or "").strip()]
    if empty:
        print("warning: empty code answers (will fail): %s" % ", ".join(empty))
    by_ch = {}
    for q, v in raw.items():
        by_ch.setdefault(v["c"], []).append((int(q), v["t"], v["a"]))
    for c in by_ch:
        by_ch[c].sort()

    t = Cdp(a.cdp) if a.cdp else Http()
    if not a.cdp:
        try:
            ok, msg = login(t, a.id, a.pwd)
        except Blocked as e:
            sys.exit("blocked: %s" % e)
        if not ok:
            sys.exit(msg)

    chapters, msg = course_chapters(t, course)
    if msg:
        sys.exit(msg)
    keyed = [c for c in chapters if str(c) in by_ch]
    skipped = [c for c in chapters if str(c) not in by_ch]
    if a.only:
        want = {s.strip() for s in a.only.split(",")}
        keyed = [c for c in keyed if str(c) in want]

    print("track=%s course=%s chapters=%d keyed=%d no_key=%d"
          % (a.track, course, len(chapters), len(keyed), len(skipped)))
    if skipped:
        print("  no answer key for: %s" % ",".join(str(c) for c in skipped))
    if a.dry:
        for c in keyed:
            code, st = ch_state(t, c)
            print("  %s  http=%s  done=%s  diamond=%s"
                  % (c, code, bool(st.get("completed_at")), dia_of(st)))
        return

    t0 = time.time()
    done = fail = total_dia = 0
    for i, ch in enumerate(keyed, 1):
        ok, info = solve_chapter(t, ch, by_ch[str(ch)], a.force)
        if ok:
            done += 1
            _, st = ch_state(t, ch)
            total_dia += dia_of(st) or 0
            print("  [%2d/%2d] %s  ok   %s  (diamonds %d)"
                  % (i, len(keyed), ch, info, total_dia), flush=True)
        else:
            fail += 1
            print("  [%2d/%2d] %s  FAIL %s" % (i, len(keyed), ch, info), flush=True)

    code, txt = t.call(BASE + "/api/study/students/courses/%s/diamond" % course)
    print("\nsolved %d/%d  failed %d  diamonds %d  time %ds"
          % (done, len(keyed), fail, total_dia, time.time() - t0))
    print("dashboard diamond counter:", txt.strip() if code == 200 else "n/a")


if __name__ == "__main__":
    main()
