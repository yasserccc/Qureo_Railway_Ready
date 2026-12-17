
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
import http.cookiejar
import html

HERE = os.path.dirname(os.path.abspath(__file__))


def _load_env():
    p = os.path.join(HERE, ".env")
    if not os.path.exists(p):
        return
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_env()

TG = os.environ.get("TELEGRAM_BOT_TOKEN", "9019718058:AAFkaf3Z9H6-0Vqw50FkyQL28TUcFlao64g").strip()
BASE = os.environ.get("QUREO_BASE", "https://me-tp.qureo.education")
PORTAL = os.environ.get("QUREO_PORTAL", "https://me-portal.qureo.education")
ADMIN_SET = {p.strip() for p in os.environ.get("ADMIN_IDS", "7042947487").replace(";", ",").split(",")
             if p.strip() and p.strip().isdigit()}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

ANSWER_DIR = os.path.join(HERE, "answers")

COURSES = {
    "js-ar": {"title": "أولى ثانوي — برمجة عربي", "content": "javascript_ar", "answers": os.path.join(ANSWER_DIR, "first_secondary_arabic.json"), "available": True},
    "js-en": {"title": "أولى ثانوي — برمجة English", "content": "javascript_en", "answers": os.path.join(ANSWER_DIR, "first_secondary_english.json"), "available": True},
    "js-2-ar": {"title": "تانية ثانوي — JavaScript", "content": "javascript_ar", "answers": os.path.join(ANSWER_DIR, "second_secondary_javascript.json"), "available": True},
    "py-2": {"title": "تانية ثانوي — Python", "content": "python_short_ar", "answers": os.path.join(ANSWER_DIR, "second_secondary_python.json"), "available": True},
    "fin-2": {"title": "تانية ثانوي — مالية", "content": "financial_literacy_ar", "answers": os.path.join(ANSWER_DIR, "second_secondary_financial.json"), "available": True, "engine": "financial"},
}

CHAPTER_COUNTS = {"js-ar": 42, "js-en": 42, "js-2-ar": 54, "py-2": 25}
ANSWER_COUNTS = {"js-ar": 266, "js-en": 266, "js-2-ar": 335, "py-2": 153}
CHAPTER_RANGES = {
    "js-ar": (90001, 90042),
    "js-en": (30001, 30042),
    "js-2-ar": (90001, 90054),
    "py-2": (511001, 511025),
}

CONTENT_ALIASES = {
    "javascript_ar": "js-ar", "javascript_en": "js-en",
    "python_short_ar": "py-2", "python_ar": "py-2", "python": "py-2",
    "financial_literacy_ar": "fin-2",
}

def load_course_answers(course):
    if course not in COURSES or COURSES[course].get("engine") == "financial":
        raise ValueError("مسار الإجابات غير صالح للمحرك الحالي")
    path = COURSES[course]["answers"]
    if not os.path.isfile(path):
        raise FileNotFoundError("ملف الإجابات غير موجود: %s" % path)
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, dict) or not raw:
        raise ValueError("ملف الإجابات فارغ أو تنسيقه غير صحيح")
    expected_answers = ANSWER_COUNTS[course]
    if len(raw) != expected_answers:
        raise ValueError("عدد الإجابات في %s هو %d، والمطلوب %d" %
                         (os.path.basename(path), len(raw), expected_answers))
    by_ch = {}
    seen_qids = set()
    allowed_types = {"choice", "description", "code", "fitb"}
    for qid, item in raw.items():
        if not isinstance(item, dict) or not {"c", "t", "a"}.issubset(item):
            raise ValueError("صيغة إجابة غير مكتملة عند السؤال %s" % qid)
        try:
            qid_int = int(qid)
            chapter = int(item["c"])
        except (TypeError, ValueError):
            raise ValueError("معرّف سؤال أو فصل غير رقمي: %s" % qid)
        if qid_int in seen_qids:
            raise ValueError("معرّف سؤال مكرر: %s" % qid)
        seen_qids.add(qid_int)
        if not str(qid).startswith(str(chapter)):
            raise ValueError("السؤال %s غير مطابق للفصل %s" % (qid, chapter))
        typ = str(item["t"]).strip().lower()
        if typ not in allowed_types:
            raise ValueError("نوع سؤال غير مدعوم عند %s: %s" % (qid, typ))
        answer = item["a"]
        if answer is None or answer == "":
            raise ValueError("إجابة فارغة عند السؤال %s" % qid)
        if typ == "choice":
            try:
                answer = int(answer)
            except (TypeError, ValueError):
                raise ValueError("اختيار غير رقمي عند السؤال %s" % qid)
        by_ch.setdefault(chapter, []).append((qid_int, typ, answer))
    for chapter in by_ch:
        by_ch[chapter].sort(key=lambda row: row[0])
    chapters = sorted(by_ch)
    expected_count = CHAPTER_COUNTS[course]
    expected_first, expected_last = CHAPTER_RANGES[course]
    expected_chapters = list(range(expected_first, expected_last + 1))
    if len(chapters) != expected_count or chapters != expected_chapters:
        raise ValueError("تغطية الفصول في %s غير مطابقة: %d فصلًا من %s إلى %s" %
                         (os.path.basename(path), len(chapters),
                          chapters[0] if chapters else "-", chapters[-1] if chapters else "-"))
    return {ch: by_ch[ch] for ch in chapters}, chapters


BY_CH, CHAPTERS = load_course_answers("js-ar")



DB_PATH = os.path.abspath(os.environ.get("DATABASE_PATH", os.path.join(HERE, "data.db")))
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
DB = sqlite3.connect(DB_PATH, check_same_thread=False)
DB.row_factory = sqlite3.Row
DB.execute("PRAGMA busy_timeout=5000")
DB.execute("PRAGMA foreign_keys=ON")
DB.execute("PRAGMA journal_mode=WAL")
DBL = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  uid TEXT PRIMARY KEY, name TEXT, uname TEXT, joined INTEGER,
  banned INTEGER DEFAULT 0, is_admin INTEGER DEFAULT 0,
  acc_bonus INTEGER DEFAULT 0, daily_bonus INTEGER DEFAULT 0,
  sub_until INTEGER DEFAULT 0, invited_by TEXT, invites INTEGER DEFAULT 0,
  sub_max_accounts INTEGER DEFAULT 0, referral_credit INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT, sid TEXT, label TEXT,
  added INTEGER, last_solve INTEGER DEFAULT 0, solves INTEGER DEFAULT 0,
  course TEXT DEFAULT 'js-ar',
  UNIQUE(uid, sid)
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT, sid TEXT, ts INTEGER,
  solved INTEGER, total INTEGER, perfect INTEGER, seconds INTEGER, ok INTEGER
);
CREATE TABLE IF NOT EXISTS codes(
  code TEXT PRIMARY KEY, acc INTEGER, days INTEGER, made_by TEXT,
  made INTEGER, used_by TEXT, used INTEGER, max_accounts INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS force_channels(id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT UNIQUE, title TEXT, invite_url TEXT);
"""

with DBL:
    DB.executescript(SCHEMA)
    for k, v in (("max_accounts", "3"), ("daily_solves", "1"),
                 ("bot_on", "1"), ("mode", "free")):
        DB.execute("INSERT OR IGNORE INTO settings(k,v) VALUES(?,?)", (k, v))
    DB.commit()
    for statement in ("ALTER TABLE users ADD COLUMN sub_max_accounts INTEGER DEFAULT 0",
                      "ALTER TABLE users ADD COLUMN referral_credit INTEGER DEFAULT 0",
                      "ALTER TABLE codes ADD COLUMN max_accounts INTEGER DEFAULT 0",
                      "ALTER TABLE accounts ADD COLUMN course TEXT DEFAULT 'js-ar'"):
        try:
            DB.execute(statement)
        except sqlite3.OperationalError:
            pass
    DB.commit()


def setting(k, default=None):
    with DBL:
        r = DB.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def set_setting(k, v):
    with DBL:
        DB.execute("INSERT INTO settings(k,v) VALUES(?,?) "
                   "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
        DB.commit()


def q(sql, args=()):
    with DBL:
        return DB.execute(sql, args).fetchall()


def x(sql, args=()):
    with DBL:
        DB.execute(sql, args)
        DB.commit()


def user(uid, msg=None):
    r = q("SELECT * FROM users WHERE uid=?", (str(uid),))
    if r:
        u = dict(r[0])
    else:
        name = (msg or {}).get("from", {}).get("first_name", "")
        uname = (msg or {}).get("from", {}).get("username", "")
        inviter = None
        x("INSERT INTO users(uid,name,uname,joined,invited_by) VALUES(?,?,?,?,?)",
          (str(uid), name, uname, int(time.time()), inviter))
        u = dict(q("SELECT * FROM users WHERE uid=?", (str(uid),))[0])
    if str(uid) in ADMIN_SET and not u["is_admin"]:
        x("UPDATE users SET is_admin=1 WHERE uid=?", (str(uid),))
        u["is_admin"] = 1
    if u["sub_until"] and u["sub_until"] < time.time():
        x("UPDATE users SET sub_until=0, sub_max_accounts=0 WHERE uid=?", (str(uid),))
        u["sub_until"] = 0
        u["acc_bonus"] = 0
        u["daily_bonus"] = 0
    return u


def active_subscription(u):
    return bool(u.get("sub_until", 0) and int(u["sub_until"]) > int(time.time()))


def limits(u):
    if u.get("is_admin"):
        return 999999, 999999
    if active_subscription(u):
        return max(1, int(u.get("sub_max_accounts") or 3)), 999999
    return (int(setting("max_accounts", "3")) + int(u.get("acc_bonus") or 0),
            int(setting("daily_solves", "1")) + int(u.get("daily_bonus") or 0))


def can_use_bot(u):
    return bool(u.get("is_admin") or setting("mode", "free") == "free" or active_subscription(u))


def referral_link(uid):
    me = tg("getMe").get("result", {}).get("username", "Qureosolver123bot")
    return "https://t.me/%s?start=ref_%s" % (me, uid)


def solves_today(uid):
    start = int(time.time()) - 86400
    r = q("SELECT COUNT(*) c FROM runs WHERE uid=? AND ts>?", (str(uid), start))
    return r[0]["c"]


def accounts(uid):
    return [dict(r) for r in q("SELECT * FROM accounts WHERE uid=? ORDER BY id", (str(uid),))]


def log(uid, action, detail=""):
    try:
        x("INSERT INTO logs(ts,uid,action,detail) VALUES(?,?,?,?)",
          (int(time.time()), str(uid), action, str(detail)[:200]))
    except Exception:
        pass


with DBL:
    try:
        DB.execute("ALTER TABLE runs ADD COLUMN dia INTEGER DEFAULT 0")
    except Exception:
        pass

with DBL:
    DB.executescript("CREATE TABLE IF NOT EXISTS logs("
                     "id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, uid TEXT,"
                     "action TEXT, detail TEXT);")
    DB.commit()




class Client:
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

    def set_cookie(self, name, value, domain):
        ck = http.cookiejar.Cookie(
            version=0, name=name, value=value, port=None, port_specified=False,
            domain=domain, domain_specified=True, domain_initial_dot=domain.startswith("."),
            path="/", path_specified=True, secure=True, expires=None, discard=False,
            comment=None, comment_url=None, rest={"HttpOnly": None}, rfc2109=False)
        self.jar.set_cookie(ck)

    def api(self, path, method="GET", body=None):
        return self.call(BASE + path, method, body)


class Blocked(Exception):
    pass


def _cf_block(code, txt):
    """CloudFront geo/WAF block only — an HTML SPA page is NOT a block."""
    return code == 403 and ("CloudFront" in txt or "<TITLE>ERROR" in txt)


def login(c, sid, pwd):
    code, txt = c.call(PORTAL + "/oauth2/password-login", "POST",
                   {"student_id": sid, "password": pwd})
    if _cf_block(code, txt):
        raise Blocked()
    if code not in (200, 201, 204):
        return False
    c.set_cookie("student_selected_content_id", "javascript_ar", "me-tp.qureo.education")
    code, txt = c.api("/api/study/students/me")
    if _cf_block(code, txt):
        raise Blocked()
    return code == 200 and txt.strip().startswith("{")


def select_course(c, content_id):
    """يختار الكورس ويأكد إن السيرفر فتح الـAPI."""
    codes = [content_id]
    code, txt = c.api("/api/study/students/courses")
    try:
        for row in json.loads(txt):
            cid = row.get("id")
            if cid and cid not in codes:
                codes.append(cid)
    except Exception:
        pass
    for cid in codes:
        c.set_cookie("student_selected_content_id", cid, "me-tp.qureo.education")
        code, txt = c.api("/api/study/students/me")
        if code == 200:
            try:
                cur = json.loads(txt).get("course_code")
            except Exception:
                cur = None
            if cur:
                return cur
    return None


def ch_state(c, ch):
    code, txt = _retry_api(c, "/api/study/students/chapters/%s" % ch)
    if code != 200:
        return code, {}
    try:
        state = json.loads(txt)
        return 200, state if isinstance(state, dict) else {}
    except Exception:
        return 200, {}


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str) and v.strip().lstrip("-").isdigit():
        return int(v.strip())
    return None


def dia_of(st):
    for k in ("diamond", "diamonds", "diamond_count", "gems", "gem", "diamond_num"):
        d = _int(st.get(k))
        if d is not None:
            return d
    return None


def best_of(st):
    for k in ("best_correct_count", "correct_count", "best", "correct", "best_score"):
        d = _int(st.get(k))
        if d is not None:
            return d
    return None


def ensure_chapter(c, ch):
    code, _ = ch_state(c, ch)
    if code == 403:
        raise Blocked()
    if code == 200:
        return True
    lecture_id = int(ch) * 1000 + 10
    code, txt = _retry_api(c, "/api/study/students/lectures/%s" % lecture_id, "PUT", {})
    if code == 403:
        raise Blocked()
    state_code, _ = ch_state(c, ch)
    if state_code == 403:
        raise Blocked()
    if state_code == 200:
        return True
    code, txt = _retry_api(c, "/api/study/students/chapters/%s/test" % ch, "PUT")
    if code == 403:
        raise Blocked()
    state_code, _ = ch_state(c, ch)
    if state_code == 403:
        raise Blocked()
    return state_code == 200


TRANSIENT_HTTP = {0, 408, 425, 429, 500, 502, 503, 504}


def _retry_api(c, path, method="GET", body=None, tries=3):
    last = (0, "no response")
    for attempt in range(tries):
        last = c.api(path, method, body)
        code, txt = last
        if code not in TRANSIENT_HTTP:
            return code, txt
        if attempt + 1 < tries:
            time.sleep(0.35 * (attempt + 1))
    return last


def _response_reason(txt):
    raw = str(txt or "").strip()
    if not raw:
        return "بدون تفاصيل من الخادم"
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            for key in ("message", "detail", "error", "errors", "description"):
                value = obj.get(key)
                if value:
                    return str(value).replace("\n", " ")[:140]
    except Exception:
        pass
    return re.sub(r"\s+", " ", raw)[:140]


def _body_says_missing_question(txt):
    value = str(txt or "").lower()
    markers = (
        "not found", "question not found", "not a test question",
        "review question", "review_questions", "test question not found",
        "السؤال غير موجود", "سؤال المراجعة",
    )
    return any(marker in value for marker in markers)


def _body_says_already_answered(txt):
    value = str(txt or "").lower()
    return any(marker in value for marker in (
        "already answered", "already submitted", "already completed",
        "تمت الإجابة", "تمت الاجابة", "تم الإرسال مسبقًا",
    ))


def _success_body_is_rejected(txt):
    try:
        obj = json.loads(txt)
    except Exception:
        return False, ""
    if not isinstance(obj, dict):
        return False, ""
    for key in ("accepted", "success", "is_correct", "correct"):
        if obj.get(key) is False:
            return True, _response_reason(txt)
    status = str(obj.get("status", "")).lower()
    if status in {"incorrect", "rejected", "failed", "wrong"}:
        return True, _response_reason(txt)
    return False, ""


def _submit_answer(c, qid, typ, ans):
    if typ == "choice":
        tail = "choice"
        body = {"choice_id": int(ans)}
    elif typ in {"description", "code", "fitb"}:
        tail = "description"
        body = {"answer_code": ans}
    else:
        return False, {"qid": qid, "http": 0, "reason": "نوع السؤال غير مدعوم"}

    test_path = "/api/study/students/test-questions/%s/answer/%s" % (qid, tail)
    review_path = "/api/study/students/review-questions/%s/answer/%s" % (qid, tail)
    code, txt = _retry_api(c, test_path, "PUT", body)
    route = "test"
    if code == 403:
        raise Blocked()
    if code == 404 or (code == 400 and _body_says_missing_question(txt)):
        code, txt = _retry_api(c, review_path, "PUT", body)
        route = "review"
        if code == 403:
            raise Blocked()

    if code in (200, 201, 202, 204):
        rejected, reason = _success_body_is_rejected(txt)
        if rejected:
            return False, {"qid": qid, "http": code, "route": route, "reason": reason}
        return True, {"qid": qid, "http": code, "route": route}
    if code in (400, 409) and _body_says_already_answered(txt):
        return True, {"qid": qid, "http": code, "route": route, "already": True}
    return False, {"qid": qid, "http": code, "route": route,
                   "reason": _response_reason(txt)}


def solve_chapter(c, ch, by_ch):
    if not ensure_chapter(c, ch):
        return False, {"reason": "الفصل غير متاح أو لم يفتح بعد"}
    code, st = ch_state(c, ch)
    if code == 403:
        raise Blocked()
    if st.get("completed_at"):
        return True, {"dia": dia_of(st), "best": best_of(st), "skipped": True}

    code, txt = _retry_api(c, "/api/study/chapters/%s" % ch)
    if code == 403:
        raise Blocked()
    if code != 200:
        return False, {"reason": "تعذر قراءة بيانات الفصل (HTTP %s): %s" % (code, _response_reason(txt))}
    try:
        chapter_data = json.loads(txt)
        lids = [l["id"] for l in chapter_data.get("lectures", []) if isinstance(l, dict) and "id" in l]
    except Exception:
        return False, {"reason": "بيانات الفصل غير مفهومة"}

    for lid in lids:
        c1, body = _retry_api(c, "/api/study/students/lectures/%s" % lid, "PUT", {})
        if c1 == 403:
            raise Blocked()
        if c1 not in (200, 201, 202, 204, 400):
            return False, {"reason": "تعذر فتح الدرس %s (HTTP %s): %s" % (lid, c1, _response_reason(body))}
        c1, body = _retry_api(c, "/api/study/students/lectures/%s/complete" % lid, "PUT", {})
        if c1 == 403:
            raise Blocked()
        if c1 not in (200, 201, 202, 204, 400):
            return False, {"reason": "تعذر تأكيد الدرس %s (HTTP %s): %s" % (lid, c1, _response_reason(body))}

    c1, body = _retry_api(c, "/api/study/students/chapters/%s/test" % ch, "PUT")
    if c1 == 403:
        raise Blocked()
    if c1 not in (200, 201, 202, 204, 400):
        return False, {"reason": "تعذر بدء اختبار الفصل (HTTP %s): %s" % (c1, _response_reason(body))}

    rejected = []
    for qid, typ, ans in by_ch[ch]:
        ok, info = _submit_answer(c, qid, typ, ans)
        if not ok:
            rejected.append(info)
        time.sleep(0.12)

    for attempt in range(5):
        code, st = ch_state(c, ch)
        if code == 403:
            raise Blocked()
        if code == 200 and st.get("completed_at"):
            return True, {"dia": dia_of(st), "best": best_of(st), "rejected": rejected}
        if attempt < 4:
            time.sleep(0.6)

    reason = "الفصل لم يُغلق بعد إرسال الإجابات"
    if rejected:
        reason = "الخادم لم يقبل %d إجابة من أصل %d" % (len(rejected), len(by_ch[ch]))
    return False, {"dia": dia_of(st) if isinstance(st, dict) else None,
                   "best": best_of(st) if isinstance(st, dict) else None,
                   "rejected": rejected, "reason": reason}


def run_solve(uid, sid, pwd, on_progress, course="js-ar"):
    """Returns verified completion plus any rejected answers and unattempted chapters."""
    c = Client()
    try:
        by_ch, chapters = load_course_answers(course)
    except Exception as exc:
        return {"error": "تعذر تحميل ملف إجابات المادة: %s" % str(exc)[:160]}
    t0 = time.time()
    try:
        if not login(c, sid, pwd):
            return {"error": "بيانات الدخول غلط أو الحساب مش موجود."}
    except Blocked:
        return {"error": "المنصة رافضة الاتصال من IP السيرفر (403). شغّل البوت من IP مصري."}

    try:
        cur = select_course(c, COURSES.get(course, COURSES["js-ar"]).get("content", "javascript_ar"))
    except Blocked:
        return {"error": "الاتصال اتحجب (403)."}
    if not cur:
        return {"error": "الحساب مش متاح عليه الكورس ده، أو المنصة رفضت اختيار الكورس."}
    want = COURSES.get(course, COURSES["js-ar"]).get("content", "javascript_ar")
    if cur != want:
        return {"error": "الحساب مسجّل على كورس %s مش %s. اختار المادة الصح." % (cur, want)}

    done = 0
    seen = {}
    max_dia = 5 * len(chapters)
    failed_chapters = []
    rejected_answers = []
    unattempted = []
    for i, ch in enumerate(chapters, 1):
        try:
            ok, info = solve_chapter(c, ch, by_ch[ch])
        except Blocked:
            return {"error": "الاتصال اتحجب في نص الطريق (403)."}
        except Exception as exc:
            ok, info = False, {"reason": str(exc)[:140]}
        if ok:
            done += 1
            d = info.get("dia")
            if d is not None:
                seen[ch] = d
        else:
            failed_chapters.append({"chapter": ch, "reason": info.get("reason", "تعذر إكمال الفصل")})
            rejected_answers.extend(info.get("rejected", []))
            unattempted = chapters[i:]
            on_progress(done, len(chapters), sum(seen.values()), max_dia)
            break
        if i % 5 == 0 or i == len(chapters):
            on_progress(done, len(chapters), sum(seen.values()), max_dia)

    dia_final = perfect = completed_verified = 0
    for ch in chapters:
        code, st = ch_state(c, ch)
        if code == 403:
            return {"error": "الاتصال اتحجب أثناء مراجعة النتيجة النهائية (403)."}
        d = dia_of(st) if code == 200 else None
        if code == 200 and st.get("completed_at"):
            completed_verified += 1
        if d is None:
            d = seen.get(ch, 0)
        dia_final += d
        if d >= 5:
            perfect += 1
    return {"solved": completed_verified, "total": len(chapters), "perfect": perfect,
            "dia": dia_final, "max_dia": max_dia,
            "seconds": int(time.time() - t0),
            "failed_chapters": failed_chapters,
            "rejected_answers": rejected_answers,
            "unattempted_chapters": unattempted}





def tg(method, **params):
    url = "https://api.telegram.org/bot%s/%s" % (TG, method)
    data = json.dumps(params).encode()
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"ok": False, "description": str(e)}
    except Exception as e:
        return {"ok": False, "description": str(e)}


def send(chat, text, kb=None):
    p = {"chat_id": chat, "text": _premium_text(text), "parse_mode": "HTML",
         "disable_web_page_preview": True}
    if kb:
        p["reply_markup"] = {"inline_keyboard": kb}
    return tg("sendMessage", **p)


def _plain_custom_emoji_text(value):
    return re.sub(r'<tg-emoji emoji-id="[0-9]+">([^<]*)</tg-emoji>', r'\1', _premium_text(value))


def _reply_button_style(label):
    value = str(label).strip().casefold()
    danger_words = ("حذف", "مسح", "إلغاء", "الغاء", "إيقاف", "ايقاف", "حظر", "تعطيل", "رفض")
    success_words = ("ابدأ", "ابدا", "ربط", "إضافة", "اضافة", "تأكيد", "تاكيد", "تفعيل", "متابعة", "تحقق", "حل")
    if any(word in value for word in danger_words):
        return "danger"
    if any(word in value for word in success_words):
        return "success"
    return "primary"


def send_reply(chat, text, rows=None, resize=True):
    rows = rows or [
        ["🏠 الرئيسية", "⚡ ابدأ الحل"],
        ["📚 حساباتي", "➕ ربط حساب"],
        ["📊 إحصائياتي", "🎟️ الاشتراك"],
        ["🎁 الدعوات", "❔ المساعدة"],
    ]
    clean_rows = []
    fallback_rows = []
    has_custom_icons = False
    for row in rows:
        clean_row = []
        fallback_row = []
        for item in row:
            options = item if isinstance(item, dict) else {"text": item}
            original = str(options.get("text", ""))
            icon = _leading_emoji(original)
            custom_id = options.get("icon_custom_emoji_id")
            if not custom_id and icon:
                custom_id = EMOJI_IDS.get(_emoji_key(icon))
            label = original[len(icon):].lstrip() if icon and custom_id else original
            style = options.get("style") or _reply_button_style(label)
            button = {"text": label, "style": style}
            if custom_id:
                button["icon_custom_emoji_id"] = str(custom_id)
                has_custom_icons = True
            clean_row.append(button)
            fallback_row.append({"text": original, "style": style})
        clean_rows.append(clean_row)
        fallback_rows.append(fallback_row)
    markup = {"keyboard": clean_rows,
              "resize_keyboard": resize, "is_persistent": True}
    result = tg("sendMessage", chat_id=chat, text=_premium_text(text), parse_mode="HTML",
                disable_web_page_preview=True, reply_markup=markup)
    if (has_custom_icons and result.get("ok") is False and
            any(term in str(result.get("description", "")).casefold()
                for term in ("custom emoji", "icon_custom_emoji_id", "premium", "emoji"))):
        fallback_markup = {"keyboard": fallback_rows,
                           "resize_keyboard": resize, "is_persistent": True}
        return tg("sendMessage", chat_id=chat, text=_plain_custom_emoji_text(text), parse_mode="HTML",
                  disable_web_page_preview=True, reply_markup=fallback_markup)
    return result


def delete_message(chat, message_id):
    if message_id:
        tg("deleteMessage", chat_id=chat, message_id=message_id)


def edit(chat, mid, text, kb=None):
    p = {"chat_id": chat, "message_id": mid, "text": _premium_text(text), "parse_mode": "HTML",
         "disable_web_page_preview": True}
    if kb:
        p["reply_markup"] = {"inline_keyboard": kb}
    return tg("editMessageText", **p)


def cb_answer(cid, text="", alert=False):
    tg("answerCallbackQuery", callback_query_id=cid, text=text, show_alert=alert)


def _load_emoji_ids():
    path = os.path.join(HERE, "emoji_ids.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): str(v).strip() for k, v in data.items() if str(v).strip()}
    except Exception:
        return {}


EMOJI_IDS = _load_emoji_ids()
EMOJI_ALIASES = {
    "⚡️": "💎", "⚡": "💎", "➕": "🔗", "❔": "🤔", "❓": "🤔",
    "🎟️": "🔑", "🎟": "🔑", "⚙️": "🛠", "⚙": "🛠", "❌": "🚫",
    "⚠️": "🚫", "⚠": "🚫", "✅": "🟢", "⛔": "🛑", "🆔": "👤",
    "⏱": "🕒", "⏱️": "🕒", "✦": "💎", "⬅️": "🔁", "⬅": "🔁",
    "➡️": "🔁", "➡": "🔁", "🆓": "🟢", "⏯": "🔄", "⏯️": "🔄",
}

def _emoji_key(value):
    return EMOJI_ALIASES.get(value, value)

def _leading_emoji(value):
    value = str(value)
    for token in sorted(set(EMOJI_IDS) | set(EMOJI_ALIASES), key=len, reverse=True):
        if value.startswith(token):
            return token
    match = EMOJI_PATTERN.match(value)
    return match.group(0) if match else ""

def _premium_text(value):
    text = str(value)
    tokens = sorted(set(EMOJI_IDS) | set(EMOJI_ALIASES), key=len, reverse=True)
    for token in tokens:
        key = _emoji_key(token)
        custom_id = EMOJI_IDS.get(key)
        if custom_id:
            text = text.replace(token, '<tg-emoji emoji-id="%s">%s</tg-emoji>' % (custom_id, key))
        elif token in EMOJI_ALIASES:
            text = text.replace(token, '')
    return text
EMOJI_PATTERN = re.compile(r"^(?:[\U0001F1E6-\U0001F1FF]{2}|[\U0001F300-\U0001FAFF][\uFE0F\u200D\U0001F3FB-\U0001F3FF]*(?:\u200D[\U0001F300-\U0001FAFF][\uFE0F\u200D\U0001F3FB-\U0001F3FF]*)*)")


def btn(text, data, style=None):
    if style is None:
        if data.startswith(("del:", "ag:wipe:", "ag:unsub:")) or data.startswith("ag:ban:"):
            style = "danger"
        elif data in ("add", "redeem", "check_sub") or data.startswith(("solve:", "solvecourse:", "a_mode:free")):
            style = "success"
        else:
            style = "primary"
    result = {"text": text, "callback_data": data, "style": style}
    icon = _leading_emoji(text)
    if icon:
        key = _emoji_key(icon)
        custom_id = EMOJI_IDS.get(key)
        result["text"] = text[len(icon):].lstrip()
        if custom_id:
            result["icon_custom_emoji_id"] = custom_id
    return result



STATE = {}
LOCK = threading.Lock()
SOLVE_SLOTS = threading.Semaphore(3)

MAIN_KB = [
    [btn("➕ ربط حساب", "add", "success"), btn("📚 حساباتي", "list")],
    [btn("⚡️ ابدأ الحل", "list", "success"), btn("📊 إحصائياتي", "me")],
    [btn("🎟️ الاشتراك", "redeem"), btn("🎁 الدعوات", "invite")],
    [btn("❔ المساعدة", "help")],
]

ADMIN_KB = [
    [btn("🎟️ الاشتراكات والأكواد", "a_subscriptions", "success"), btn("👥 المستخدمون", "a_users:0")],
    [btn("📣 الإذاعة", "a_cast")],
    [btn("🧭 وضع التشغيل", "a_mode"), btn("⚙️ الإعدادات", "a_set")],
    [btn("📊 حالة النظام", "a_health"), btn("🧾 سجل العمليات", "a_logs")],
]


def home_text(u):
    max_acc, per_day = limits(u)
    used = len(accounts(u["uid"]))
    left = max(0, per_day - solves_today(u["uid"]))
    sub = "مفعل" if active_subscription(u) else "غير مفعل"
    mode = "اشتراكات فقط" if setting("mode", "free") == "subscription" else "مجاني"
    status = "متاح" if setting("bot_on", "1") == "1" else "متوقف مؤقتًا"
    return (
        "<b>QUREO PREMIUM</b>  <code>STUDENT SPACE</code>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "<i>مساحتك لإدارة حساباتك التعليمية ومتابعة الحل.</i>\n\n"
        "<b>ملفك الشخصي</b>\n"
        "👤 %s\n"
        "🆔 <code>%s</code>\n\n"
        "<b>ملخص الحساب</b>\n"
        "🔗 الحسابات: <b>%d / %d</b>\n"
        "⚡️ عمليات الحل المتبقية اليوم: <b>%d / %d</b>\n"
        "🎟️ الاشتراك: <b>%s</b>\n"
        "🧭 النظام: <b>%s</b>\n"
        "📡 حالة الخدمة: <b>%s</b>\n"
        "🎁 الدعوات الناجحة: <b>%d</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "<i>اختار الخدمة المطلوبة من لوحة الأزرار.</i>"
        % (html.escape(u["name"] or "مستخدم"), u["uid"], used, max_acc,
           left, per_day, sub, mode, status, u.get("invites", 0))
    )





def run_financial_solve(sid, pwd, on_progress):
    try:
        from course_tools.second_secondary_financial.fin_solver import run as financial_run
        return financial_run(
            sid, pwd,
            on_progress=on_progress,
            answers_path=os.path.join(ANSWER_DIR, "second_secondary_financial.json"),
            max_minutes=180
        )
    except Exception as exc:
        return {"error": "تعذر تشغيل محرك المالية: %s" % str(exc)[:180]}


def do_solve(chat, uid, acct, pwd, mid=None, course=None):
    global SOLVE_SLOTS
    u = user(uid)
    max_acc, per_day = limits(u)
    if solves_today(uid) >= per_day:
        send(chat, "⛔️ خلصت عدد عمليات الحل المسموح لك النهاردة (%d).\n"
                   "تقدر ترجع بكرة، أو تفعّل كود صلاحية." % per_day,
             [[btn("🎟️ تفعيل كود", "redeem")], [btn("🏠 الرئيسية", "home")]])
        return
    with SOLVE_SLOTS:
        msg = send(chat, "⏳ ببدأ أحل الحساب <code>%s</code>..." % acct["sid"])
        mid2 = msg.get("result", {}).get("message_id")
        last = [0]

        course = course or acct.get("course") or "js-ar"

        def prog(done, total, dia, max_dia):
            if time.time() - last[0] < 4 and done != total:
                return
            last[0] = time.time()
            if mid2:
                if course == "fin-2":
                    text = "⏳ جاري متابعة منهج المالية...\n<b>%d/%d</b> عنصر مكتمل" % (done, total)
                else:
                    text = "⏳ باحل... <b>%d/%d</b> فصل ✔\n💎 الألماس: <b>%d/%d</b>" % (done, total, dia, max_dia)
                edit(chat, mid2, text)

        if course == "fin-2":
            fres = run_financial_solve(acct["sid"], pwd, prog)
            if fres.get("error"):
                res = {"error": fres["error"]}
            else:
                res = {
                    "solved": int(fres.get("completed", 0)),
                    "total": int(fres.get("total", 0)),
                    "perfect": 0,
                    "dia": 0,
                    "max_dia": 0,
                    "seconds": int(fres.get("seconds", 0)),
                    "financial": True,
                    "skipped": int(fres.get("skipped", 0)),
                    "items_done": int(fres.get("done", 0))
                }
        else:
            res = run_solve(uid, acct["sid"], pwd, prog, course=course)
        if res.get("error"):
            if mid2:
                edit(chat, mid2, "❌ " + res["error"])
            else:
                send(chat, "❌ " + res["error"])
            return
        run_ok = int(res["solved"] == res["total"])
        x("INSERT INTO runs(uid,sid,ts,solved,total,perfect,seconds,ok,dia)"
          " VALUES(?,?,?,?,?,?,?,?,?)",
          (str(uid), acct["sid"], int(time.time()), res["solved"], res["total"],
           res["perfect"], res["seconds"], run_ok, res["dia"]))
        x("UPDATE accounts SET last_solve=?, solves=solves+1, course=? WHERE id=?",
          (int(time.time()), course, acct["id"]))
        stop_at = res.get("failed_chapters", [{}])[0].get("chapter") if res.get("failed_chapters") else ""
        log(uid, "solve", "%s %s/%s %s" % (acct["sid"], res["solved"], res["total"], stop_at))
        if res.get("financial"):
            text = ("🎉 <b>انتهت عملية المالية</b>\n━━━━━━━━━━━━━━\n"
                    "📚 المادة: <b>%s</b>\n"
                    "🆔 الحساب: <code>%s</code>\n"
                    "📊 العناصر المكتملة: <b>%d/%d</b>\n"
                    "⏭ العناصر المتخطاة: <b>%d</b>\n"
                    "⏱ الوقت: <b>%d ثانية</b>"
                    % (COURSES[course]["title"], acct["sid"], res["solved"],
                       res["total"], res["skipped"], res["seconds"]))
        else:
            complete = res["solved"] == res["total"]
            title = "🎉 <b>خلص الحل بالكامل</b>" if complete else "⚠️ <b>الحل توقف قبل اكتمال كل الفصول</b>"
            text = (title + "\n━━━━━━━━━━━━━━\n"
                    "📚 الأداة: <b>%s</b>\n"
                    "🆔 الحساب: <code>%s</code>\n"
                    "📚 فصول مكتملة: <b>%d/%d</b>\n"
                    "💎 الألماس: <b>%d/%d</b>\n"
                    "🏆 فصول 5/5: <b>%d</b>\n"
                    "⏱ الوقت: <b>%d ثانية</b>"
                    % (COURSES.get(course, COURSES["js-ar"])["title"], acct["sid"],
                       res["solved"], res["total"], res["dia"],
                       res["max_dia"], res["perfect"], res["seconds"]))
            failures = res.get("failed_chapters", [])
            if failures:
                first = failures[0]
                text += "\n\n❌ <b>الفصل الذي توقف عنده الحل:</b> <code>%s</code>\n%s" % (
                    first.get("chapter"), html.escape(first.get("reason", "تعذر إكمال الفصل"))[:250])
            rejected = res.get("rejected_answers", [])
            if rejected:
                lines = ["<code>%s (HTTP %s)</code>" % (x.get("qid"), x.get("http")) for x in rejected[:12]]
                text += "\n\n🔎 <b>إجابات رفضها الخادم:</b>\n" + "\n".join(lines)
            pending = res.get("unattempted_chapters", [])
            if pending:
                text += "\n\n⏭️ <b>فصول لم تبدأ بسبب توقف التسلسل:</b> <code>%s</code>" % ", ".join(map(str, pending))[:900]
        kb = [[btn("📋 حساباتي", "list")], [btn("🏠 الرئيسية", "home")]]
        if mid2:
            edit(chat, mid2, text, kb)
        else:
            send(chat, text, kb)


def account_menu(chat, uid, aid):
    r = q("SELECT * FROM accounts WHERE id=? AND uid=?", (aid, str(uid)))
    if not r:
        return send(chat, "الحساب مش موجود.")
    a = dict(r[0])
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(a["last_solve"])) if a["last_solve"] else "لسه"
    course_title = COURSES.get(a.get("course") or "js-ar", COURSES["js-ar"])["title"]
    send(chat, "<b>تفاصيل الحساب</b>\n━━━━━━━━━━━━━━━━━━━━\n🆔 <code>%s</code>\n📚 آخر مسار: <b>%s</b>\n🔁 عدد العمليات: <b>%d</b>\n🕒 آخر تشغيل: <b>%s</b>\n━━━━━━━━━━━━━━━━━━━━\n<i>تقدر تختار مسارًا مختلفًا في كل عملية.</i>"
         % (a["sid"], course_title, a["solves"], when),
         [[btn("⚡️ اختيار المسار وبدء الحل", "solve:%d" % a["id"], "success")],
          [btn("🗑 حذف الحساب", "del:%d" % a["id"], "danger"), btn("⬅️ رجوع", "list")]])


def handle_callback(cq):
    chat = cq["message"]["chat"]["id"]
    mid = cq["message"]["message_id"]
    uid = str(cq["from"]["id"])
    data = cq.get("data", "")
    u = user(uid, cq)
    if u.get("banned") and not u.get("is_admin"):
        return cb_answer(cq["id"], "حسابك محظور من استخدام البوت.", True)
    cb_answer(cq["id"])
    if not can_use_bot(u) and not u["is_admin"] and data not in ("redeem",):
        return edit(chat, mid, "🔒 فعّل كود اشتراك لاستخدام البوت.",
                    [[btn("🎟️ تفعيل كود", "redeem")]])

    if data == "home":
        return edit(chat, mid, home_text(u), MAIN_KB)
    if data == "help":
        return edit(chat, mid,
                    "ℹ️ <b>طريقة الاستخدام</b>\n\n"
                    "1️⃣ اضغط «ربط حساب» وابعت رقم الطالب.\n"
                    "2️⃣ ابعت كلمة المرور مرة واحدة للتأكيد (مش بنخزنها).\n"
                    "3️⃣ افتح «حساباتي» واختر الحساب المطلوب.\n"
                    "4️⃣ اضغط «اختيار المسار وبدء الحل» وحدد الصف والمادة.\n"
                    "5️⃣ ابعت كلمة المرور لبدء العملية.\n\n"
                    "كلمة المرور لا تُحفظ في قاعدة البيانات، ويتم حذف رسالتها من المحادثة قدر الإمكان.\n"
                    "المسارات المتاحة: أولى عربي، أولى English، تانية JavaScript، تانية Python، تانية مالية.",
                    [[btn("🏠 الرئيسية", "home")]])
    if data == "me":
        rs = q("SELECT * FROM runs WHERE uid=?", (uid,))
        tot = sum(r["solved"] for r in rs)
        perf = sum(r["perfect"] for r in rs)
        dia = sum((r["dia"] or 0) for r in rs)
        return edit(chat, mid,
                    "📊 <b>احصائياتي</b>\n━━━━━━━━━━━━━━\n"
                    "🔗 حسابات مربوطة: <b>%d</b>\n"
                    "⚡️ مرات الحل: <b>%d</b>\n"
                    "📚 فصول متحلولة: <b>%d</b>\n"
                    "💎 إجمالي الألماس: <b>%d</b>\n"
                    "🏆 فصول 5/5: <b>%d</b>"
                    % (len(accounts(uid)), len(rs), tot, dia, perf),
                    [[btn("🏠 الرئيسية", "home")]])
    if data == "invite":
        u = user(uid)
        return edit(chat, mid,
                    "🎁 <b>نظام دعوة الأصدقاء</b>\n\n"
                    "رابطك الخاص:\n<code>%s</code>\n\n"
                    "كل 10 دعوات جديدة تبدأ البوت من رابطك = حساب إضافي مجاني.\n"
                    "دعواتك: <b>%d</b> | المكافآت: <b>%d</b>\n"
                    "المتبقي للمكافأة التالية: <b>%d</b>"
                    % (referral_link(uid), u.get("invites", 0),
                       u.get("referral_credit", 0), 10 - (u.get("invites", 0) % 10)),
                    [[btn("🏠 الرئيسية", "home")]])
    if data == "add":
        with LOCK:
            STATE[uid] = {"flow": "add_sid"}
        return edit(chat, mid,
                    "✦ <b>ربط حساب جديد</b>\n━━━━━━━━━━━━━━━━━━\nابعت رقم الطالب فقط.\n<i>اختيار المادة بيكون وقت تشغيل الحل، وتقدر تغيّره كل مرة.</i>",
                    [[btn("❌ إلغاء", "home", "danger")]])
    if data == "list":
        accs = accounts(uid)
        if not accs:
            return edit(chat, mid, "مفيش حسابات مربوطة.\nاضغط «ربط حساب» الأول.",
                        [[btn("➕ ربط حساب", "add")], [btn("🏠 الرئيسية", "home")]])
        kb = [[btn("🆔 " + a["sid"], "acct:%d" % a["id"])] for a in accs[:20]]
        kb.append([btn("➕ ربط حساب", "add")])
        kb.append([btn("🏠 الرئيسية", "home")])
        return edit(chat, mid, "📋 <b>حساباتك</b> (%d)\nاضغط على الحساب للتحكم:" % len(accs), kb)
    if data.startswith("acct:"):
        return account_menu(chat, uid, int(data.split(":")[1]))
    if data.startswith("del:"):
        aid = int(data.split(":")[1])
        x("DELETE FROM accounts WHERE id=? AND uid=?", (aid, uid))
        log(uid, "unlink", aid)
        return edit(chat, mid, "🗑 اتحذف.", [[btn("📋 حساباتي", "list")]])
    if data.startswith("solve:"):
        aid = int(data.split(":")[1])
        r = q("SELECT * FROM accounts WHERE id=? AND uid=?", (aid, uid))
        if not r:
            return edit(chat, mid, "الحساب مش موجود.")
        kb = [
            [btn("🇪🇬 أولى ثانوي · عربي", "solvecourse:%d:js-ar" % aid, "success"),
             btn("🇬🇧 أولى ثانوي · English", "solvecourse:%d:js-en" % aid)],
            [btn("💻 تانية ثانوي · JavaScript", "solvecourse:%d:js-2-ar" % aid, "success")],
            [btn("🐍 تانية ثانوي · Python", "solvecourse:%d:py-2" % aid)],
            [btn("💼 تانية ثانوي · مالية", "solvecourse:%d:fin-2" % aid, "success")],
            [btn("⬅️ رجوع", "acct:%d" % aid)],
        ]
        return edit(chat, mid, "<b>اختيار المسار الدراسي</b>\n━━━━━━━━━━━━━━━━━━━━\nالحساب: <code>%s</code>\n\nاختار المادة اللي عايز تبدأها. تقدر تغيّر اختيارك في كل مرة." % dict(r[0])["sid"], kb)
    if data.startswith("course_unavailable:"):
        course = data.split(":", 1)[1]
        info = COURSES.get(course, {})
        return cb_answer(cq["id"], info.get("reason", "المسار غير متاح حاليًا."), True)
    if data.startswith("solvecourse:"):
        _, aid_s, course = data.split(":", 2)
        aid = int(aid_s)
        if course not in COURSES or not COURSES[course].get("available", False):
            return cb_answer(cq["id"], COURSES.get(course, {}).get("reason", "المادة غير متاحة"), True)
        r = q("SELECT * FROM accounts WHERE id=? AND uid=?", (aid, uid))
        if not r:
            return edit(chat, mid, "الحساب مش موجود.")
        with LOCK:
            STATE[uid] = {"flow": "solve_pass", "aid": aid, "course": course}
        return edit(chat, mid, "✦ <b>تأكيد بيانات الدخول</b>\n━━━━━━━━━━━━━━━━━━\nالمادة: <b>%s</b>\nالحساب: <code>%s</code>\n\nابعت كلمة المرور لبدء الحل:" % (COURSES[course]["title"], dict(r[0])["sid"]), [[btn("❌ إلغاء", "home")]])
    if data == "redeem":
        with LOCK:
            STATE[uid] = {"flow": "redeem"}
        return edit(chat, mid, "🎟️ ابعت كود الصلاحية:", [[btn("❌ إلغاء", "home")]])

    
    if data.startswith("a_") or data.startswith("au:") or data.startswith("ag:"):
        if not u["is_admin"]:
            return cb_answer(cq["id"], "للأدمن بس.", True)
        if data == "a_mode":
            mode = setting("mode", "free")
            return edit(chat, mid,
                        "🧭 <b>وضع تشغيل البوت</b>\n\nالحالي: <b>%s</b>\n\n"
                        "المجاني: الجميع بالحدود المجانية والمشترك يحتفظ بمميزاته.\n"
                        "الاشتراكات: الاستخدام للمشتركين فقط."
                        % ("مجاني" if mode == "free" else "اشتراكات"),
                        [[btn("🆓 تفعيل المجاني", "a_mode:free")],
                         [btn("🎟️ تفعيل الاشتراكات", "a_mode:subscription")],
                         [btn("⬅️ رجوع", "a_home")]])
        if data.startswith("a_mode:"):
            mode = data.split(":", 1)[1]
            if mode in ("free", "subscription"):
                set_setting("mode", mode)
                log(uid, "mode", mode)
            return edit(chat, mid, "✅ تم تغيير وضع التشغيل.", [[btn("⬅️ لوحة الأدمن", "a_home")]])
        if data == "a_togglebot":
            set_setting("bot_on", "0" if setting("bot_on", "1") == "1" else "1")
            log(uid, "bot_toggle", setting("bot_on"))
            return edit(chat, mid, "✅ تم تحديث حالة البوت.",
                        [[btn("⚙️ الإعدادات", "a_set")], [btn("⬅️ رجوع", "a_home")]])
        if data == "a_set":
            return edit(chat, mid,
                        "⚙️ <b>الإعدادات الحالية</b>\n\n"
                        "🔗 أقصى حسابات للعضو: <b>%s</b>\n"
                        "⚡️ عمليات الحل اليومية: <b>%s</b>\n"
                        "🟢 البوت شغال: <b>%s</b>"
                        % (setting("max_accounts"), setting("daily_solves"),
                           "أيوه" if setting("bot_on") == "1" else "لأ"),
                        [[btn("🔗 تعديل أقصى حسابات", "a_setacc")],
                         [btn("⚡️ تعديل الحد اليومي", "a_setday")],
                         [btn("⏯ تشغيل / إيقاف البوت", "a_togglebot")],
                         [btn("⬅️ رجوع", "a_home")]])
        if data in ("a_setacc", "a_setday"):
            with LOCK:
                STATE[uid] = {"flow": data}
            return edit(chat, mid, "ابعت الرقم الجديد:", [[btn("❌ إلغاء", "a_home")]])
        if data == "a_home":
            return edit(chat, mid, admin_text(), ADMIN_KB)
        if data.startswith("a_users:"):
            page = int(data.split(":")[1])
            rows = q("SELECT * FROM users ORDER BY joined DESC LIMIT 7 OFFSET ?", (page * 7,))
            n = q("SELECT COUNT(*) c FROM users")[0]["c"]
            kb = []
            for r in rows:
                kb.append([btn(("🚫 " if r["banned"] else "") + (r["name"] or r["uid"])[:20]
                               + " | " + str(len(accounts(r["uid"]))), "au:" + r["uid"])])
            nav = []
            if page > 0:
                nav.append(btn("⬅️", "a_users:%d" % (page - 1)))
            if (page + 1) * 7 < n:
                nav.append(btn("➡️", "a_users:%d" % (page + 1)))
            if nav:
                kb.append(nav)
            kb.append([btn("⬅️ رجوع", "a_home")])
            return edit(chat, mid, "👥 <b>المستخدمين</b> (%d)\nصفحة %d" % (n, page + 1), kb)
        if data.startswith("au:"):
            t = data.split(":", 1)[1]
            r = q("SELECT * FROM users WHERE uid=?", (t,))
            if not r:
                return edit(chat, mid, "مش موجود.", [[btn("⬅️", "a_users:0")]])
            tu = dict(r[0])
            return edit(chat, mid,
                        "👤 <b>%s</b>\n🆔 <code>%s</code>\n"
                        "🔗 حسابات: <b>%d</b>\n⚡️ عمليات: <b>%d</b>\n"
                        "🚫 محظور: <b>%s</b>\n🎟️ بونص حسابات: <b>%d</b> | يومي: <b>%d</b>"
                        % (tu["name"], tu["uid"], len(accounts(tu["uid"])),
                           len(q("SELECT * FROM runs WHERE uid=?", (tu["uid"],))),
                           "أيوه" if tu["banned"] else "لأ",
                           tu["acc_bonus"], tu["daily_bonus"], tu.get("invites", 0)),
                        [[btn("🚫 حظر" if not tu["banned"] else "✅ فك الحظر", "ag:ban:" + t),
                          btn("🎁 بونص +1", "ag:bonus:" + t)],
                         [btn("🗑 حذف حساباته", "ag:wipe:" + t)],
                         [btn("⛔ إلغاء اشتراكه", "ag:unsub:" + t)],
                         [btn("⬅️ رجوع", "a_users:0")]])
        if data.startswith("ag:"):
            _, act, t = data.split(":", 2)
            if act == "ban":
                x("UPDATE users SET banned=1-banned WHERE uid=?", (t,))
            elif act == "bonus":
                x("UPDATE users SET acc_bonus=acc_bonus+1, daily_bonus=daily_bonus+1 WHERE uid=?", (t,))
            elif act == "wipe":
                x("DELETE FROM accounts WHERE uid=?", (t,))
            elif act == "unsub":
                x("UPDATE users SET sub_until=0,sub_max_accounts=0 WHERE uid=?", (t,))
            log(uid, "admin_" + act, t)
            return edit(chat, mid, "تم ✅", [[btn("⬅️ رجوع", "au:" + t)]])
        if data == "a_subscriptions":
            available = q("SELECT COUNT(*) c FROM codes WHERE used=0 OR used IS NULL")[0]["c"]
            used = q("SELECT COUNT(*) c FROM codes WHERE used IS NOT NULL")[0]["c"]
            return edit(chat, mid,
                        "🎟️ <b>إدارة الاشتراكات</b>\n"
                        "━━━━━━━━━━━━━━\n"
                        "🟢 أكواد متاحة: <b>%d</b>\n"
                        "🔵 أكواد مستخدمة: <b>%d</b>\n\n"
                        "اختر العملية المطلوبة:" % (available, used),
                        [[btn("➕ إنشاء كود جديد", "a_newcode", "success")],
                         [btn("⬅️ لوحة الأدمن", "a_home")]])
        if data == "a_newcode":
            with LOCK:
                STATE[uid] = {"flow": "code_acc"}
            return edit(chat, mid,
                        "🎟️ <b>إنشاء اشتراك جديد — 1 من 2</b>\n"
                        "━━━━━━━━━━━━━━\n"
                        "كم حسابًا يمكن للمستخدم ربطه كحد أقصى؟\n"
                        "مثال: <code>5</code>",
                        [[btn("❌ إلغاء", "a_subscriptions")]])
        if data == "a_cast":
            with LOCK:
                STATE[uid] = {"flow": "cast"}
            return edit(chat, mid, "📣 ابعت نص الإذاعة:", [[btn("❌ إلغاء", "a_home")]])
        if data == "a_logs":
            rows = q("SELECT * FROM logs ORDER BY id DESC LIMIT 15")
            txt = "🧾 <b>آخر العمليات</b>\n\n" + "\n".join(
                "• %s | %s | %s" % (time.strftime("%H:%M", time.localtime(r["ts"])),
                                    r["action"], r["detail"][:25]) for r in rows)
            return edit(chat, mid, txt[:3500] or "مفيش", [[btn("⬅️ رجوع", "a_home")]])
        if data == "a_health":
            us = q("SELECT COUNT(*) c FROM users")[0]["c"]
            ac = q("SELECT COUNT(*) c FROM accounts")[0]["c"]
            rn = q("SELECT COUNT(*) c FROM runs")[0]["c"]
            return edit(chat, mid,
                        "🔄 <b>حالة البوت</b>\n\n👥 مستخدمين: <b>%d</b>\n"
                        "🔗 حسابات: <b>%d</b>\n⚡️ عمليات حل: <b>%d</b>\n"
                        "🐍 Python: %s" % (us, ac, rn, sys.version.split()[0]),
                        [[btn("⬅️ رجوع", "a_home")]])


def admin_text():
    total_users = q("SELECT COUNT(*) c FROM users")[0]["c"]
    total_accounts = q("SELECT COUNT(*) c FROM accounts")[0]["c"]
    total_runs = q("SELECT COUNT(*) c FROM runs")[0]["c"]
    available_codes = q("SELECT COUNT(*) c FROM codes WHERE used=0 OR used IS NULL")[0]["c"]
    mode = "🆓 مجاني" if setting("mode", "free") == "free" else "🎟️ اشتراكات فقط"
    status = "🟢 يعمل" if setting("bot_on", "1") == "1" else "🔴 متوقف"
    return ("🛠 <b>مركز إدارة البوت</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "📡 حالة التشغيل: <b>%s</b>\n"
            "🧭 وضع الاستخدام: <b>%s</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "👥 إجمالي المستخدمين: <b>%d</b>\n"
            "🔗 الحسابات المرتبطة: <b>%d</b>\n"
            "⚡️ عمليات الحل المسجلة: <b>%d</b>\n"
            "🎟️ الأكواد المتاحة: <b>%d</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "اختر القسم الذي تريد إدارته من الأزرار بالأسفل:" %
            (status, mode, total_users, total_accounts, total_runs, available_codes))



def handle_message(msg):
    chat = msg["chat"]["id"]
    uid = str(msg["from"]["id"])
    text = (msg.get("text") or "").strip()
    u = user(uid, msg)

    if u["banned"]:
        return send(chat, "🚫 حسابك محظور.")

    if text == "/cancel":
        STATE.pop(uid, None)
        return send(chat, "تم إلغاء العملية الحالية.", [[btn("🏠 الرئيسية", "home")]])

    if text.startswith("/start"):
        x("UPDATE users SET name=?, uname=? WHERE uid=?",
          (msg["from"].get("first_name", ""), msg["from"].get("username", ""), uid))
        parts = text.split(maxsplit=1)
        if len(parts) > 1 and parts[1].startswith("ref_"):
            inviter = parts[1][4:]
            row = q("SELECT invited_by FROM users WHERE uid=?", (uid,))
            if inviter.isdigit() and inviter != uid and row and not row[0]["invited_by"]:
                x("UPDATE users SET invited_by=? WHERE uid=?", (inviter, uid))
                x("UPDATE users SET invites=invites+1 WHERE uid=?", (inviter,))
                ir = q("SELECT invites,referral_credit FROM users WHERE uid=?", (inviter,))
                if ir and ir[0]["invites"] // 10 > ir[0]["referral_credit"]:
                    x("UPDATE users SET acc_bonus=acc_bonus+1,referral_credit=referral_credit+1 WHERE uid=?",
                      (inviter,))
                    send(inviter, "🎉 مكافأة دعوة! كسبت حسابًا إضافيًا مجانيًا.")
                log(uid, "referred_by", inviter)
        log(uid, "start", "")
        if not can_use_bot(u):
            return send(chat, "🔒 البوت يعمل حاليًا بنظام الاشتراكات. فعّل كود اشتراك للتشغيل.",
                        [[btn("🎟️ تفعيل كود", "redeem")]])
        rows = [["🏠 الرئيسية", "⚡ ابدأ الحل"], ["📚 حساباتي", "➕ ربط حساب"],
                ["📊 إحصائياتي", "🎟️ الاشتراك"], ["🎁 الدعوات", "❔ المساعدة"]]
        if u["is_admin"]:
            rows.append(["🛠 لوحة الإدارة"])
        return send_reply(chat, home_text(u), rows)

    if text == "/admin":
        admins = q("SELECT COUNT(*) c FROM users WHERE is_admin=1")[0]["c"]
        if not u["is_admin"] and admins == 0 and not ADMIN_SET:
            x("UPDATE users SET is_admin=1 WHERE uid=?", (uid,))
            send(chat, "✅ بقيت أول أدمن للبوت.")
        if not q("SELECT is_admin FROM users WHERE uid=?", (uid,))[0]["is_admin"]:
            return send(chat, "للأدمن بس.")
        return send(chat, admin_text(), ADMIN_KB)

    if setting("bot_on") != "1" and not u["is_admin"]:
        return send(chat, "🛑 البوت متوقف مؤقتًا.")
    if (not can_use_bot(u) and not text.startswith("/")
            and (STATE.get(uid) or {}).get("flow") != "redeem"):
        return send(chat, "🔒 لازم تفعّل كود اشتراك لاستخدام البوت.",
                    [[btn("🎟️ تفعيل كود", "redeem")]])

    shortcuts = {
        "الرئيسية": "home", "🏠 الرئيسية": "home",
        "حساباتي": "list", "📚 حساباتي": "list",
        "ابدأ الحل": "list", "⚡ ابدأ الحل": "list", "⚡️ ابدأ الحل": "list",
        "ربط حساب": "add", "➕ ربط حساب": "add",
        "إحصائياتي": "me", "📊 إحصائياتي": "me",
        "الاشتراك": "redeem", "🎟️ الاشتراك": "redeem", "🎟 الاشتراك": "redeem",
        "الدعوات": "invite", "🎁 الدعوات": "invite",
        "المساعدة": "help", "❔ المساعدة": "help",
        "لوحة الإدارة": "a_home", "🛠 لوحة الإدارة": "a_home"
    }
    if text in shortcuts and not (STATE.get(uid) or {}).get("flow"):
        action = shortcuts[text]
        if action == "home":
            return send_reply(chat, home_text(u))
        if action == "add":
            STATE[uid] = {"flow": "add_sid"}
            return send(chat, "✦ <b>ربط حساب جديد</b>\nابعت رقم الطالب فقط.\nاختيار المادة بيكون عند بدء الحل.")
        if action == "list":
            accs = accounts(uid)
            if not accs:
                return send(chat, "لا توجد حسابات مرتبطة بعد.", [[btn("➕ ربط حساب", "add")]])
            return send(chat, "✦ <b>حساباتك المرتبطة</b>\nاختر حسابًا لعرض التفاصيل:", [[btn("🆔 " + a["sid"], "acct:%d" % a["id"])] for a in accs[:20]])
        if action == "a_home" and u["is_admin"]:
            return send(chat, admin_text(), ADMIN_KB)
        data = {"me":"me", "redeem":"redeem", "invite":"invite", "help":"help"}.get(action)
        if data == "redeem":
            STATE[uid] = {"flow":"redeem"}
            return send(chat, "🎟️ ابعت كود الاشتراك:")
        if data == "invite":
            return send(chat, "🎁 رابط الدعوة الخاص بك:\n<code>%s</code>" % referral_link(uid))
        if data == "help":
            return send(chat, "✦ <b>مركز المساعدة</b>\nاربط حسابك أولًا، ثم افتح حساباتي واختر «ابدأ الحل» وحدد المادة لهذه العملية.")
        if data == "me":
            rs = q("SELECT * FROM runs WHERE uid=?", (uid,))
            return send(chat, "📊 <b>إحصائياتك</b>\nالحسابات: <b>%d</b>\nعمليات الحل: <b>%d</b>" % (len(accounts(uid)), len(rs)))

    st = STATE.get(uid) or {}
    flow = st.get("flow")

    if flow == "add_sid":
        if not text.isdigit():
            return send(chat, "رقم الطالب لازم يكون أرقام. جرّب تاني:")
        max_acc, _ = limits(u)
        if len(accounts(uid)) >= max_acc:
            STATE.pop(uid, None)
            return send(chat, "⛔️ وصلت للحد الأقصى (%d حسابات).\n"
                              "فعّل كود صلاحية عشان تربط أكتر." % max_acc,
                        [[btn("🎟️ تفعيل كود", "redeem")]])
        if q("SELECT 1 FROM accounts WHERE sid=? AND uid<>?", (text, uid)):
            STATE.pop(uid, None)
            return send(chat, "الحساب مربوط بمستخدم تاني.")
        st["sid"] = text
        st["flow"] = "add_pass"
        STATE[uid] = st
        return send(chat, "🔑 ابعت كلمة المرور مرة واحدة للتأكيد.\n"
                          "<i>مش بنخزنها، بتتطلب كل مرة تحل.</i>")

    if flow == "add_pass":
        STATE.pop(uid, None)
        delete_message(chat, msg.get("message_id"))
        sid, pwd = st.get("sid"), text
        send(chat, "⏳ بتأكد الدخول...")
        try:
            c = Client()
            ok = login(c, sid, pwd)
        except Blocked:
            return send(chat, "❌ المنصة رافضة الاتصال من IP السيرفر (403).")
        if not ok:
            return send(chat, "❌ بيانات غلط. جرّب تربط تاني.",
                        [[btn("➕ ربط حساب", "add")]])
        course = "js-ar"
        x("INSERT OR IGNORE INTO accounts(uid,sid,added,course) VALUES(?,?,?,?)",
          (uid, sid, int(time.time()), course))
        log(uid, "link", sid)
        a = q("SELECT * FROM accounts WHERE uid=? AND sid=?", (uid, sid))[0]
        return send(chat, "✦ <b>تم ربط الحساب بنجاح</b>\n━━━━━━━━━━━━━━━━━━\n🆔 <code>%s</code>\nيمكنك اختيار أي مادة عند بدء الحل." % sid,
                    [[btn("⚡️ حل الآن", "solve:%d" % a["id"])],
                     [btn("📋 حساباتي", "list")]])

    if flow == "solve_pass":
        STATE.pop(uid, None)
        delete_message(chat, msg.get("message_id"))
        aid = st.get("aid")
        r = q("SELECT * FROM accounts WHERE id=? AND uid=?", (aid, uid))
        if not r:
            return send(chat, "الحساب مش موجود.")
        threading.Thread(target=do_solve,
                         args=(chat, uid, dict(r[0]), text),
                         kwargs={"course": st.get("course", "js-ar")}, daemon=True).start()
        return

    if flow == "redeem":
        STATE.pop(uid, None)
        code = text.upper()
        r = q("SELECT * FROM codes WHERE code=?", (code,))
        if not r or r[0]["used"]:
            return send(chat, "❌ كود غلط أو مستخدم.",
                        [[btn("🏠 الرئيسية", "home")]])
        c = dict(r[0])
        until = int(time.time()) + c["days"] * 86400
        if c.get("max_accounts"):
            x("UPDATE users SET sub_max_accounts=?, sub_until=?, acc_bonus=0, daily_bonus=0 WHERE uid=?",
              (c["max_accounts"], until, uid))
            max_text = c["max_accounts"]
            daily_text = "حل بدون حد يومي"
        else:
            x("UPDATE users SET acc_bonus=acc_bonus+?, daily_bonus=daily_bonus+1, sub_until=? WHERE uid=?",
              (c["acc"], until, uid))
            max_text = c["acc"]
            daily_text = "عملية حل إضافية يوميًا"

        x("UPDATE codes SET used_by=?, used=? WHERE code=?", (uid, int(time.time()), code))
        log(uid, "redeem", code)
        return send(chat, "🎉 اتفعل الكود!\n"
                          "حد الحسابات: %d\n%s\nلمدة %d يوم"
                    % (max_text, daily_text, c["days"]), [[btn("🏠 الرئيسية", "home")]])


    if flow == "cast" and u["is_admin"]:
        STATE.pop(uid, None)
        rows = q("SELECT uid FROM users WHERE banned=0")
        ok = 0
        for r in rows:
            if send(r["uid"], text):
                ok += 1
            time.sleep(0.05)
        return send(chat, "📣 الإذاعة وصلت لـ %d/%d" % (ok, len(rows)))

    if flow in ("a_setacc", "a_setday") and u["is_admin"]:
        STATE.pop(uid, None)
        if not text.isdigit():
            return send(chat, "رقم بس.")
        set_setting("max_accounts" if flow == "a_setacc" else "daily_solves", text)
        return send(chat, "✅ اتحفظ.", [[btn("🛠 لوحة الأدمن", "a_home")]])

    send(chat, "مش فاهم 🤔", [[btn("🏠 الرئيسية", "home")]])


def poll():
    off = None
    identity = tg("getMe")
    if not identity.get("ok"):
        raise RuntimeError("Telegram getMe failed: %s" % identity.get("description", "unknown error"))
    me = identity.get("result", {})
    print("bot @%s running" % me.get("username"), flush=True)
    while True:
        p = {"timeout": 30}
        if off is not None:
            p["offset"] = off
        res = tg("getUpdates", **p)
        if not res.get("ok"):
            print("Telegram polling error: %s" % res.get("description", "unknown error"), flush=True)
            time.sleep(5)
            continue
        for up in res.get("result", []) or []:
            off = up["update_id"] + 1
            try:
                if up.get("callback_query"):
                    threading.Thread(target=handle_callback,
                                     args=(up["callback_query"],), daemon=True).start()
                elif up.get("message"):
                    threading.Thread(target=handle_message,
                                     args=(up["message"],), daemon=True).start()
            except Exception as e:
                print("err", e, flush=True)
        time.sleep(0.3)


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[1] in ("--solve", "--check"):
        sid, pwd = sys.argv[2], sys.argv[3]
        track = sys.argv[4] if len(sys.argv) > 4 else "js-ar"
        if sys.argv[1] == "--solve" and track == "fin-2":
            from course_tools.second_secondary_financial.fin_solver import run as financial_run
            result = financial_run(
                sid, pwd,
                on_progress=lambda d, t, _a, _b: print("%d/%d items" % (d, t), flush=True),
                answers_path=os.path.join(ANSWER_DIR, "second_secondary_financial.json"),
                max_minutes=180
            )
            print(result)
            sys.exit(0 if not result.get("error") else 1)
        c = Client()
        try:
            ok = login(c, sid, pwd)
        except Blocked:
            print("BLOCKED 403"); sys.exit(2)
        print("login:", ok)
        if sys.argv[1] == "--check":
            sys.exit(0 if ok else 1)
        r = run_solve("cli", sid, pwd,
                      lambda d, t, dia, max_dia: print("%d/%d diamonds=%d/%d" %
                                                       (d, t, dia, max_dia), flush=True),
                      course=track)
        print(r)
    else:
        if not TG:
            print("ERROR: TELEGRAM_BOT_TOKEN is missing. Create a .env file from .env.example.", flush=True)
            sys.exit(1)
        try:
            poll()
        except KeyboardInterrupt:
            print("Bot stopped.", flush=True)
        except Exception as exc:
            print("FATAL: %s" % exc, flush=True)
            sys.exit(1)
