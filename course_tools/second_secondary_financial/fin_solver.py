#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SPRIX Learning Square — الثقافة المالية (subject 7) API-only solver.

Fast path notes:
  * كل طلبات المنهج بتتبعت بكاش-باستر (?_=<ms>) لأن الـCDN بيكاش الرد
    وبيخلّي العنصر الجديد يبان "مقفول" دقيقتين وهو مفتوح فعلاً.
  * الانتظار بعد إتمام عنصر بيمشي بهدوء (3 ثواني × محاولة واحدة) بدل
    poll سريع، لأن الرشق المتكرر بيأخّر الـ unlock جوب على السيرفر.
"""
import json, os, time, http.cookiejar, urllib.request, urllib.error

BASE = "https://egy.app.spx-learning-square.com"
SUBJECT = 7
HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(HERE))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


class Api:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, body=None, timeout=40, bust=False):
        url = BASE + path
        if bust:
            url += ("&" if "?" in url else "?") + "_=%d" % int(time.time() * 1000)
        data = None
        h = {"User-Agent": UA, "Accept": "application/json",
             "Cache-Control": "no-cache", "Pragma": "no-cache"}
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with self.op.open(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
                return r.getcode(), _json(raw), raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            return e.code, _json(raw), raw
        except Exception as e:
            return 0, None, str(e)

    def get(self, p, **kw):  return self.call("GET", p, None, **kw)
    def post(self, p, b=None, **kw): return self.call("POST", p, b if b is not None else {}, **kw)
    def put(self, p, b=None, **kw):  return self.call("PUT", p, b if b is not None else {}, **kw)


def _json(raw):
    try:
        return json.loads(raw)
    except Exception:
        return None


def err_of(j, raw=""):
    e = (j or {}).get("error") or {}
    return e.get("code") or e.get("message") or (raw or "")[:60]


def flatten(j):
    items = []
    for u in (j or {}).get("data") or []:
        for s in u.get("sections") or []:
            for it in s.get("items") or []:
                items.append(it)
    return items


def fetch_items(api):
    s, j, raw = api.get("/api/v1/subjects/%d/curriculum" % SUBJECT, bust=True)
    if s != 200 or not j:
        raise RuntimeError("curriculum %s %s" % (s, err_of(j, raw)))
    return flatten(j)


def load_answers(path=None):
    path = path or os.path.join(PROJECT_ROOT, "answers", "second_secondary_financial.json")
    try:
        with open(path, encoding="utf-8") as stream:
            d = json.load(stream)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("تعذر تحميل ملف إجابات الثقافة المالية: %s" % exc) from exc
    if not isinstance(d, dict):
        raise ValueError("تنسيق ملف إجابات الثقافة المالية غير صحيح")
    chapters = d.get("chapters")
    tests = d.get("tests")
    if not isinstance(chapters, dict) or not chapters or not isinstance(tests, dict) or not tests:
        raise ValueError("ملف إجابات الثقافة المالية ناقص: يجب أن يحتوي chapters و tests")
    for group_name, groups in (("chapters", chapters), ("tests", tests)):
        for group_id, answers in groups.items():
            if not isinstance(answers, dict) or not answers:
                raise ValueError("مجموعة إجابات فارغة أو غير صالحة: %s/%s" % (group_name, group_id))
    return chapters, tests


def wait_unlock(api, item_id, tries=40, delay=3.0, budget=None):
    for _ in range(tries):
        time.sleep(delay)
        for it in fetch_items(api):
            if str(it.get("id")) == str(item_id):
                if it.get("is_unlocked"):
                    return it
                break
        if budget and time.time() > budget:
            break
    return None


def solve_chapter(api, it, keys):
    cid = it["id"]
    s, j, raw = api.get("/api/v1/chapters/%d/blocks" % cid, bust=True)
    if s == 403:
        return "skip", 0, 0
    if s != 200 or not j:
        return "fail", 0, 0
    data = j.get("data") or {}
    cleared = set(str(x) for x in ((data.get("chapter") or {}).get("cleared_block_ids") or []))
    blocks = [b for b in (data.get("blocks") or []) if b.get("question_id")]
    ok = bad = 0
    for b in blocks:
        if str(b["id"]) in cleared:
            continue
        opt = keys.get(str(b["question_id"]))
        if not opt:
            bad += 1
            continue
        st, jj, _ = api.post("/api/v1/chapters/%d/answer" % cid,
                             {"block_id": b["id"], "selected_option_id": opt})
        if st != 200:
            st, jj, _ = api.post("/api/v1/chapters/%d/answer" % cid,
                                 {"block_id": b["id"], "selected_option_id": opt})
        good = bool(((jj or {}).get("data") or {}).get("is_correct"))
        if st == 200 and good:
            ok += 1
        else:
            bad += 1
    cs, cj, cr = api.post("/api/v1/chapters/%d/complete" % cid, {})
    return ("done" if cs == 200 else "fail"), ok, bad


def solve_review(api, it):
    s, j, raw = api.post("/api/v1/reviews/%d/complete" % it["id"], {})
    return "done" if s == 200 else "fail"


def solve_test(api, it, keys):
    tid = it["id"]
    s, j, raw = api.post("/api/v1/tests/%d/start" % tid, {})
    if s != 200 or not j:
        return "fail", 0, 0
    data = j.get("data") or {}
    tqs = data.get("test_questions") or []
    if isinstance(tqs, dict):
        tqs = list(tqs.values())
    sent = 0
    for tq in tqs:
        opt = keys.get(str(tq.get("question_id")))
        if not opt:
            continue
        st, _, _ = api.put("/api/v1/tests/%d/questions/%s/answer" % (tid, tq["id"]),
                           {"selected_option_id": opt})
        if st in (200, 204):
            sent += 1
    ss, _, _ = api.post("/api/v1/tests/%d/submit" % tid, {})
    return ("done" if ss == 200 else "fail"), sent, len(tqs)


def run(sid, pwd, on_progress=None, answers_path=None, max_minutes=180, should_stop=None):
    """بيحل المادة كلها. المهم: بيعيد قراءة المنهج كل لفة عشان ما يعلّقش
    على عنصر مقفول أو يعدّي عناصر لسه مقفولة من لستة قديمة."""
    api = Api()
    s, j, raw = api.post("/api/v1/auth/login", {"login_id": str(sid), "password": pwd})
    if s != 200 or not (j or {}).get("success"):
        return {"error": "بيانات الدخول غلط أو الحساب مش موجود على منصة المالية."}
    ch_keys, t_keys = load_answers(answers_path)
    t0 = time.time()
    budget = t0 + max_minutes * 60
    skip = set()
    fails = {}
    solved = 0
    total = 0
    completed = 0
    last_report = 0.0
    while time.time() < budget:
        if should_stop and should_stop():
            break
        try:
            items = fetch_items(api)
        except Exception:
            time.sleep(3)
            continue
        total = len(items)
        completed = sum(1 for x in items if x.get("is_completed"))
        pend = [x for x in items
                if not x.get("is_completed") and str(x.get("id")) not in skip]
        if not pend:
            break
        it = pend[0]
        if not it.get("is_unlocked"):
            # انتظار هادي قصير: 3 ثواني وبعدها نقرأ المنهج من جديد
            time.sleep(3)
            if on_progress and time.time() - last_report > 8:
                last_report = time.time()
                on_progress(completed, total, completed, total)
            continue
        kind = it.get("item_type")
        try:
            if kind == "chapter":
                res, ok, bad = solve_chapter(api, it, ch_keys.get(str(it["id"]), {}))
            elif kind == "review":
                res, ok, bad = solve_review(api, it), 0, 0
            elif kind == "test":
                res, ok, bad = solve_test(api, it, t_keys.get(str(it["id"]), {}))
            else:
                skip.add(str(it["id"]))
                continue
        except Exception:
            res = "fail"
        if res == "done":
            solved += 1
        elif res == "skip":
            skip.add(str(it["id"]))
        else:
            fails[str(it["id"])] = fails.get(str(it["id"]), 0) + 1
            if fails[str(it["id"])] >= 2:
                skip.add(str(it["id"]))
            time.sleep(1)
        if on_progress:
            try:
                now = fetch_items(api)
                completed = sum(1 for x in now if x.get("is_completed"))
                total = len(now)
            except Exception:
                pass
            on_progress(completed, total, completed, total)
    return {"done": solved, "completed": completed, "total": total,
            "seconds": int(time.time() - t0), "skipped": len(skip)}


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("usage: fin_solver.py <id> <password>")
        raise SystemExit(2)
    out = run(sys.argv[1], sys.argv[2],
              on_progress=lambda a, b, c, d: print("  %d/%d" % (a, b), flush=True))
    print(out)
