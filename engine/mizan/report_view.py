"""How Mizan's pages look: the consultation paper, the person's statement, lawyer cards (Arabic, RTL).

The answer is laid out like a page of a classical Arabic law book: each point of the advice is the
text (متن), and the official article or court ruling it rests on sits beside it as a gloss (حاشية).
On a narrow screen the glosses fold under their point. Every string from the model or the library
is escaped; the HTML is built on one line so Streamlit's markdown leaves it alone.
"""
import datetime
import html

import legal_assistant as la

MONTHS = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر",
          "نوفمبر", "ديسمبر")

LEVELS = {  # assessment level -> (headline shown, css class)
    "strong": ("موقفك قوي مبدئياً", "lv-strong"),
    "conditional": ("موقفك جيد إذا ثبت ما يلي", "lv-cond"),
    "weak": ("موقفك ضعيف مبدئياً", "lv-weak"),
    "unclear": ("يتوقف موقفك على وقائع لم تتضح", "lv-unclear"),
}

SCALES = ('<svg class="mark" viewBox="0 0 48 48" aria-hidden="true"><g fill="none" stroke="currentColor" '
          'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M24 7v33M15 40h18M9 13h30"/>'
          '<path d="M9 13l-6 13h12zM39 13l-6 13h12z"/><path d="M3 26a6 3 0 0 0 12 0M33 26a6 3 0 0 0 12 0"/></g>'
          '<circle cx="24" cy="7" r="2.4" fill="currentColor"/></svg>')

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Arabic:wght@400;500;600&family=Noto+Naskh+Arabic:wght@400;500;600;700&family=Reem+Kufi:wght@600&display=swap');
:root { --desk:#E9ECE7; --paper:#FCFCFA; --ink:#1C2924; --muted:#5B6863; --line:#D3D9D1; --green:#0E5A43;
        --green-soft:#E3EEE9; --gold:#A8843C; --amber:#8F6210; --brick:#9B2F2B; --slate:#47566E; }
.stApp { background: var(--desk); }
.stApp, .stApp input, .stApp textarea, .stApp button, .stApp label { font-family: 'IBM Plex Sans Arabic', 'Segoe UI', Tahoma, sans-serif; }
.stApp { color: var(--ink); }
[data-testid="InputInstructions"] { display: none !important; }
button[kind="primaryFormSubmit"], button[kind="primary"] { color: #fff !important; }
button[kind="primaryFormSubmit"] p, button[kind="primary"] p { color: #fff !important; }
/* Streamlit 1.66: the main area is an unnamed div beside the sidebar, and markdown blocks set text-align: left */
[data-testid="stAppViewContainer"] > div:not([data-testid="stSidebar"]):not([data-testid="stSkipToContent"]),
[data-testid="stSidebarContent"], [data-testid="stBottom"], [data-testid="stMain"] { direction: rtl; text-align: right; }
[data-testid="stMarkdownContainer"], [data-testid="stCaptionContainer"] { text-align: right; }
[data-testid="stMainBlockContainer"], .block-container { max-width: 1020px; padding-top: 1.2rem; }
[data-testid="stBottomBlockContainer"] { max-width: 1020px; }
header[data-testid="stHeader"] { background: transparent; }
[data-testid="stToolbar"], [data-testid="stDecoration"], footer, #MainMenu { display: none !important; }
.stApp textarea, .stApp input { direction: rtl; text-align: right; }
[data-testid="stMarkdownContainer"] ul, [data-testid="stMarkdownContainer"] ol { padding-right: 1.4em; padding-left: 0; }
:focus-visible { outline: 2px solid var(--green) !important; outline-offset: 2px; }

/* the conversation is a case file, not a chat: no bubbles, no avatars */
[data-testid="stChatMessage"] { direction: rtl; text-align: right; background: transparent !important; padding: 0; gap: 0; margin-bottom: 1.1rem; }
[data-testid^="stChatMessageAvatar"], [data-testid="stChatMessage"] > div:not([data-testid="stChatMessageContent"]) { display: none !important; }

/* top bar */
.topbar { display: flex; align-items: center; gap: .6rem; padding: .2rem 0 1rem; border-bottom: 1px solid var(--line); margin-bottom: 1.4rem; }
.topbar .mark { width: 34px; height: 34px; color: var(--gold); }
.wordmark { font-family: 'Reem Kufi', 'Noto Naskh Arabic', serif; font-weight: 600; font-size: 1.9rem; color: var(--green); line-height: 1; }
.topbar .tag { color: var(--muted); font-size: .92rem; margin-inline-start: auto; }

/* opening and steps */
.hero h1 { font-family: 'Noto Naskh Arabic', serif; font-weight: 700; font-size: clamp(1.7rem, 3.4vw, 2.35rem); line-height: 1.5; margin: .2rem 0 .6rem; color: var(--ink); }
.hero p { font-size: 1.06rem; line-height: 1.95; max-width: 40em; color: var(--ink); margin: 0 0 .6rem; }
.hero .basis { color: var(--muted); font-size: .92rem; }
.steps { display: flex; gap: 0; margin: 1.3rem 0 1.6rem; counter-reset: s; flex-wrap: wrap; }
.steps .s { flex: 1 1 0; min-width: 150px; padding: .55rem .2rem .55rem 1rem; border-top: 3px solid var(--line); color: var(--muted); font-size: .95rem; }
.steps .s b { font-family: 'Noto Naskh Arabic', serif; font-size: 1.15rem; margin-inline-end: .35rem; }
.steps .s.done { border-top-color: var(--gold); color: var(--ink); }
.steps .s.now { border-top-color: var(--green); color: var(--green); font-weight: 600; }
.privacy { color: var(--muted); font-size: .86rem; }

/* the person's statement */
.statement { border-inline-start: 3px solid var(--gold); padding: .2rem 1rem .3rem 0; margin: .2rem 0; }
.statement .lbl { color: var(--muted); font-size: .86rem; margin-bottom: .15rem; }
.statement p { font-family: 'Noto Naskh Arabic', serif; font-size: 1.12rem; line-height: 1.95; margin: 0; }

/* questions */
[data-testid="stForm"] { background: var(--paper); border: 1px solid var(--line); border-radius: 6px; padding: 1.3rem 1.4rem .9rem; }
.ask-intro { font-size: 1.02rem; line-height: 1.9; margin: 0 0 .6rem; }
.understood { background: var(--green-soft); border-radius: 4px; padding: .6rem .9rem; margin: .2rem 0 .9rem; font-size: .95rem; line-height: 1.85; }
.understood b.h { color: var(--green); display: block; margin-bottom: .1rem; }
.understood ul { margin: 0; padding-right: 1.2em; }
[data-testid="stForm"] [data-testid="stWidgetLabel"] p { font-weight: 600; font-size: 1rem; }
[data-testid="stForm"] [data-testid="stCaptionContainer"] { color: var(--muted); font-size: .86rem; line-height: 1.75; margin: -.2rem 0 .7rem; }
[data-testid="stRadio"] [role="radiogroup"] { gap: .4rem; flex-wrap: wrap; }
[data-testid="stRadio"] [role="radiogroup"] > label { border: 1px solid var(--line); border-radius: 999px; padding: .22rem .85rem; background: #fff; margin: 0 !important; }
[data-testid="stRadio"] [role="radiogroup"] > label:has(input:checked) { border-color: var(--green); background: var(--green-soft); color: var(--green); }
[data-testid="stRadio"] [role="radiogroup"] > label > div:first-child { display: none; }
.stButton button, [data-testid="stFormSubmitButton"] button { border-radius: 6px; font-weight: 600; }
[data-testid="stChatInput"] textarea { font-size: 1.02rem; }

/* the consultation paper */
.paper { background: var(--paper); border: 1px solid var(--line); border-radius: 4px; padding: 2rem 2.2rem 1.4rem; box-shadow: 0 1px 0 var(--line), 0 12px 28px -18px rgba(28,41,36,.35); }
.paper .kind { color: var(--muted); font-size: .88rem; }
.paper h2 { font-family: 'Noto Naskh Arabic', serif; font-weight: 700; font-size: 1.6rem; line-height: 1.55; margin: .15rem 0 .5rem; color: var(--ink); }
.paper .meta { display: flex; gap: 2rem; flex-wrap: wrap; color: var(--muted); font-size: .88rem; padding-bottom: .9rem; border-bottom: 3px double var(--gold); }
.paper .meta b { color: var(--ink); font-weight: 500; }
.verdict { margin: 1.2rem 0 .4rem; padding: .9rem 1.1rem; border-inline-start: 5px solid currentColor; background: #F6F7F3; }
.verdict .h { font-family: 'Noto Naskh Arabic', serif; font-weight: 700; font-size: 1.35rem; }
.verdict .r { color: var(--ink); font-size: 1rem; line-height: 1.85; margin-top: .2rem; }
.verdict .n { color: var(--muted); font-size: .8rem; margin-top: .35rem; }
.lv-strong { color: var(--green); } .lv-cond { color: var(--amber); } .lv-weak { color: var(--brick); } .lv-unclear { color: var(--slate); }
.summary { font-family: 'Noto Naskh Arabic', serif; font-size: 1.16rem; line-height: 2.05; margin: 1rem 0 .4rem; }
.sec { margin-top: 1.5rem; }
.sec > h3 { font-family: 'Noto Naskh Arabic', serif; font-weight: 600; font-size: 1.18rem; color: var(--green); margin: 0 0 .5rem; padding-bottom: .3rem; border-bottom: 1px solid var(--line); }
.row { display: grid; grid-template-columns: minmax(0, 1fr) 270px; gap: 1.6rem; padding: .55rem 0; border-bottom: 1px dotted var(--line); }
.row:last-child { border-bottom: 0; }
.pt { font-family: 'Noto Naskh Arabic', serif; font-size: 1.06rem; line-height: 2; }
.gls { border-inline-start: 1px solid var(--gold); padding-inline-start: .9rem; font-size: .86rem; line-height: 1.75; color: var(--muted); }
.gl + .gl { margin-top: .6rem; }
.gl .ref { color: var(--ink); font-weight: 600; }
.gl .src { display: block; }
.gl q { display: block; quotes: none; font-family: 'Noto Naskh Arabic', serif; color: var(--ink); font-size: .9rem; margin-top: .2rem; }
.gl details summary, .sources summary { cursor: pointer; color: var(--green); }
.gl .gk { color: var(--amber); }
.calc { display: grid; grid-template-columns: 11rem minmax(0, 1fr) 13rem; gap: 1rem; padding: .5rem 0; border-bottom: 1px dotted var(--line); align-items: baseline; }
.calc:last-child { border-bottom: 0; }
.calc .ci { font-weight: 600; }
.calc .cm { font-family: 'Noto Naskh Arabic', serif; line-height: 1.9; }
.calc .cr { font-weight: 600; color: var(--green); font-variant-numeric: tabular-nums; }
@media (max-width: 760px) { .calc { grid-template-columns: 1fr; gap: .2rem; } }
.unk { padding: .4rem 0; font-family: 'Noto Naskh Arabic', serif; font-size: 1.04rem; line-height: 1.95; }
.unk b { font-weight: 600; }
ol.todo { list-style: none; padding: 0; margin: 0; counter-reset: t; }
ol.todo li { counter-increment: t; position: relative; padding: .45rem 2.3rem .45rem 0; line-height: 1.85; }
ol.todo li::before { content: counter(t); position: absolute; right: 0; top: .42rem; width: 1.6rem; height: 1.6rem; border-radius: 50%; background: var(--green); color: #fff; text-align: center; font-weight: 600; font-size: .9rem; line-height: 1.6rem; }
ol.todo .a { font-weight: 600; }
ol.todo .d { display: block; color: var(--ink); font-family: 'Noto Naskh Arabic', serif; font-size: 1rem; }
ol.todo .dl { display: inline-block; margin-top: .2rem; color: var(--amber); border: 1px solid currentColor; border-radius: 3px; padding: 0 .4rem; font-size: .84rem; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 1.6rem; }
.two ul { list-style: none; padding: 0; margin: 0; }
.two li { padding: .3rem 1.3rem .3rem 0; position: relative; line-height: 1.8; font-family: 'Noto Naskh Arabic', serif; }
.two li::before { position: absolute; right: 0; font-weight: 700; }
.plus h3 { color: var(--green) !important; } .plus li::before { content: "+"; color: var(--green); }
.minus h3 { color: var(--brick) !important; } .minus li::before { content: "−"; color: var(--brick); }
ul.docs { list-style: none; padding: 0; margin: 0; display: flex; flex-wrap: wrap; gap: .4rem .6rem; }
ul.docs li { border: 1px solid var(--line); border-radius: 3px; padding: .15rem .6rem; background: #fff; font-size: .94rem; }
ul.docs li::before { content: ""; display: inline-block; width: .7em; height: .7em; border: 1.5px solid var(--green); border-radius: 2px; margin-inline-end: .4rem; vertical-align: -.05em; }
.lawyer-when { margin-top: 1.4rem; font-family: 'Noto Naskh Arabic', serif; font-size: 1.04rem; line-height: 1.95; }
.note { color: var(--slate); font-size: .9rem; margin: .8rem 0 0; }
.foot { margin-top: 1.4rem; padding-top: .8rem; border-top: 3px double var(--gold); color: var(--muted); font-size: .84rem; line-height: 1.8; }
.sources { margin-top: .7rem; }
.sources .item { padding: .7rem 0; border-bottom: 1px dotted var(--line); }
.sources .item:last-child { border-bottom: 0; }
.sources .t { color: var(--ink); font-weight: 600; }
.sources .txt { font-family: 'Noto Naskh Arabic', serif; color: var(--ink); line-height: 1.95; white-space: pre-wrap; max-height: 420px; overflow-y: auto; }
.writing { color: var(--muted); font-size: .92rem; margin-top: .8rem; }
.progress { background: var(--paper); border: 1px solid var(--line); border-radius: 4px; padding: 1.2rem 1.4rem; }
.progress .h { font-family: 'Noto Naskh Arabic', serif; font-weight: 600; font-size: 1.15rem; margin-bottom: .4rem; }
.progress li { line-height: 2; }
.progress li.done::marker { content: "✓  "; color: var(--green); }
.progress li.now { color: var(--green); font-weight: 600; }

/* lawyers */
.lawyers { margin-top: 1.4rem; }
.lawyers > h3 { font-family: 'Noto Naskh Arabic', serif; font-weight: 600; font-size: 1.15rem; margin: 0 0 .2rem; }
.lawyers .sub { color: var(--muted); font-size: .88rem; margin-bottom: .7rem; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: .8rem; }
.card { background: var(--paper); border: 1px solid var(--line); border-top: 3px solid var(--green); border-radius: 4px; padding: .9rem 1rem; }
.card .nm { font-family: 'Noto Naskh Arabic', serif; font-weight: 700; font-size: 1.1rem; }
.card dl { display: grid; grid-template-columns: auto 1fr; gap: .1rem .7rem; margin: .5rem 0; font-size: .88rem; }
.card dt { color: var(--muted); } .card dd { margin: 0; }
.card .bio { font-size: .9rem; color: var(--muted); line-height: 1.7; }
.card a.book { display: inline-block; margin-top: .6rem; background: var(--green); color: #fff !important; text-decoration: none; border-radius: 5px; padding: .35rem .9rem; font-weight: 600; font-size: .92rem; }

@media (max-width: 760px) {
  .paper { padding: 1.3rem 1.1rem 1rem; }
  .row { grid-template-columns: 1fr; gap: .4rem; }
  .gls { border-inline-start: 0; border-top: 1px solid var(--gold); padding: .4rem 0 0; }
  .two { grid-template-columns: 1fr; }
}
@media (prefers-reduced-motion: reduce) { * { transition: none !important; animation: none !important; } }
</style>
"""


def esc(text):
    return html.escape(str(text or ""))


def arabic_date(day=None):
    day = day or datetime.date.today()
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def topbar(admin=False):
    tag = "وضع المشرف" if admin else "استشارة قانونية مبدئية"
    return f'<div class="topbar">{SCALES}<span class="wordmark">ميزان</span><span class="tag">{tag}</span></div>'


def steps(current):
    """The three stages of a consultation; `current` is 1, 2 or 3 (4 = all done)."""
    names = ("تصف مشكلتك", "تجيب عن أسئلة قليلة", "تستلم ورقتك الاستشارية")
    parts = []
    for i, name in enumerate(names, 1):
        cls = "done" if i < current else "now" if i == current else ""
        parts.append(f'<div class="s {cls}"><b>{i}</b>{name}</div>')
    return '<div class="steps">' + "".join(parts) + "</div>"


def hero(n_laws, n_articles, n_cases):
    basis = (f"يستند ميزان إلى النص الرسمي لـ{n_laws} أنظمة سعودية ({n_articles} مادة) من البوابة القانونية لوزارة العدل، "
             f"وإلى {n_cases} حكماً قضائياً منشوراً.")
    return ('<div class="hero"><h1>أهلاً بك. صف مشكلتك القانونية بكلماتك.</h1>'
            '<p>اكتبها كما تحكيها لشخص تثق به، ولو باللهجة. سأسألك عن الوقائع التي يتوقف عليها الحكم في مسألتك، '
            'ثم أكتب لك ورقة استشارية: ما يقوله النظام، وما قضت به المحاكم في حالات مشابهة، وما تفعله الآن. '
            'وأقترح عليك محامياً مختصاً من شبكة ميزان إن احتجت.</p>'
            f'<p class="basis">{esc(basis)}</p></div>')


def statement(text, first=True):
    label = "مشكلتك كما كتبتها" if first else "سؤالك"
    return f'<div class="statement"><div class="lbl">{label}</div><p>{esc(text)}</p></div>'


def understood(known):
    items = "".join(f"<li>{esc(k['question'])} <b>{esc(k['answer'])}</b></li>" for k in known)
    return f'<div class="understood"><b class="h">فهمت من وصفك</b><ul>{items}</ul></div>'


# ---------------------------------------------------------------------------
# the paper
# ---------------------------------------------------------------------------

def _find_article(library, turn, law, number):
    """The cited article: one sent with the question, else any in force in the library."""
    try:
        number = int(number)
    except (TypeError, ValueError):
        return None
    target = la.normalize(law or "")
    for a, _ in turn.articles:
        if a["number"] == number and (not target or la.normalize(a["law"]).startswith(target)
                                      or target.startswith(la.normalize(a["law"]))):
            return a
    for known in library.laws:
        if target and (la.normalize(known).startswith(target) or target.startswith(la.normalize(known))):
            return library.article_at.get((known, number))
    return None


def _article_gloss(library, turn, ref, general):
    a = _find_article(library, turn, ref.get("law"), ref.get("number"))
    if a is None or ref.get("_check") == "general":
        label = f"المادة {esc(ref.get('number'))}" + (f" من {esc(ref.get('law'))}" if ref.get("law") else "")
        return (f'<div class="gl"><span class="ref">{label}</span>'
                '<span class="src gk">نصها غير مرفق في مكتبة ميزان؛ تحقق من نصها النافذ</span></div>')
    text = a["text"]
    body = (f"<q>{esc(text)}</q>" if len(text) <= 170 else
            f"<q>{esc(text[:130].rsplit(' ', 1)[0])}…</q><details><summary>النص الكامل</summary><q>{esc(text)}</q></details>")
    amended = not la.normalize(a.get("status", "")).startswith("اصل")  # shown for amended or added articles only
    status = f'<span class="src">{esc(a.get("status"))}</span>' if amended else ""
    check = ('<span class="src gk">لم تتطابق الإحالة مع نص المادة؛ راجعها قبل الاعتماد عليها</span>'
             if ref.get("_check") == "unverified" else "")
    return (f'<div class="gl"><span class="ref">المادة {a["number"]}</span><span class="src">{esc(a["law"])}</span>'
            f'{status}{check}{body}</div>')


def _judgment_gloss(case, ref):
    court = esc(case.get("court"))
    date = esc(case.get("date_hijri"))
    link = f' <a href="{esc(case["url"])}" target="_blank">نص الحكم</a>' if case.get("url") else ""
    return (f'<div class="gl"><span class="ref">[{ref}] {esc(case["title"])}</span>'
            f'<span class="src">{court}، {date}</span><span class="src">{esc(case.get("citation"))}{link}</span></div>')


def _row(point, glosses):
    side = f'<aside class="gls">{"".join(glosses)}</aside>' if glosses else '<aside class="gls"></aside>'
    return f'<div class="row"><div class="pt">{esc(point)}</div>{side}</div>'


def sources_block(turn, open_=False):
    """Every article and judgment sent with the question, in full."""
    n_a, n_j = len(turn.articles), len(turn.hits)
    if not n_a and not n_j:
        return ""
    parts = []
    for a, _ in turn.articles:
        parts.append(f'<div class="item"><div class="t">المادة {a["number"]} من {esc(a["law"])}</div>'
                     f'<div class="txt">{esc(a["text"])}</div>'
                     f'<a href="{esc(a.get("url"))}" target="_blank">النص على البوابة القانونية لوزارة العدل</a></div>')
    for ref, case, _ in turn.hits:
        link = f'<a href="{esc(case["url"])}" target="_blank">الحكم على البوابة القانونية</a>' if case.get("url") else ""
        parts.append(f'<div class="item"><div class="t">[{ref}] {esc(case["title"])}</div>'
                     f'<div>{esc(case.get("court"))}، {esc(case.get("date_hijri"))}. {esc(case.get("citation"))}</div>'
                     f'<div class="txt">{esc(case.get("summary"))}</div>{link}'
                     f'<details><summary>النص الكامل للحكم</summary><div class="txt">{esc(case["text"])}</div></details></div>')
    def count(n, one, two, few, many):  # Arabic counting: 1 and 2 without the numeral, 3-10 plural, 11+ singular
        return one if n == 1 else two if n == 2 else f"{n} {few}" if n < 11 else f"{n} {many}"

    label = []
    if n_a:
        label.append(count(n_a, "مادة واحدة", "مادتان", "مواد نظامية", "مادة نظامية"))
    if n_j:
        label.append(count(n_j, "حكم واحد", "حكمان", "أحكام قضائية", "حكماً قضائياً"))
    return (f'<details class="sources"{" open" if open_ else ""}><summary>المصادر كاملة: {" و".join(label)}</summary>'
            + "".join(parts) + "</details>")


def fact_rows(facts, turn, library):
    """What the ruling turns on: each question, the person's answer (or «لم تذكره») and why it matters,
    with the article it rests on in the margin. facts: [{question, answer, source, why, articles}]."""
    rows = []
    for f in facts:
        said = (f'<b>{esc(f["answer"])}</b> <span class="src">(من {esc(f.get("source"))})</span>' if f.get("answer")
                else '<span class="gk">لم تذكره</span>')
        point = f'<div class="pt"><b>{esc(f["question"])}</b> {said}<br>{esc(f.get("why"))}</div>'
        gl = [_article_gloss(library, turn, {"law": a["law"], "number": a["number"], "_check": "ok"}, False)
              for a in f.get("articles") or []] if library is not None else []
        rows.append(f'<div class="row">{point}<aside class="gls">{"".join(gl)}</aside></div>')
    return '<div class="sec"><h3>ما يتوقف عليه الحكم في مسألتك</h3>' + "".join(rows) + "</div>"


def deadline_items(limits):
    """limits: [{law, number, clause}] from legal_assistant.deadlines()."""
    items = "".join(f'<li><span class="a">المادة {esc(d["number"])} من {esc(d["law"])}</span>'
                    f'<span class="d">{esc(d["clause"])}</span></li>' for d in limits)
    return f'<div class="sec"><h3>مدد يجب ألا تفوتك</h3><ol class="todo">{items}</ol></div>'


def paper(report, turn, library, refs, area_label="", partial=False, kind="analysis"):
    """The consultation paper. `refs` maps a judgment number to its case (this chat's numbering).
    kind "analysis": written from the person's facts (Claude or the own model); "library": Mizan's own
    library paper (api/mizan/engine.py), which adds `facts` and `deadlines` and gives no assessment."""
    r = report or {}
    from_library = kind == "library"
    title = r.get("title") or ""
    head = (f'<div class="kind">{"ورقة مبدئية من مكتبة ميزان" if from_library else "ورقة استشارية مبدئية"}</div>'
            + (f"<h2>{esc(title)}</h2>" if title else ""))
    meta = [f"<span>التاريخ <b>{arabic_date()}</b></span>"]
    if area_label:
        meta.append(f"<span>المجال <b>{esc(area_label)}</b></span>")
    if turn.city:
        meta.append(f"<span>المدينة <b>{esc(turn.city)}</b></span>")
    out = [head, f'<div class="meta">{"".join(meta)}</div>']

    level = (r.get("assessment") or {}).get("level")
    if level in LEVELS:
        name, cls = LEVELS[level]
        reason = (r.get("assessment") or {}).get("reason") or ""
        out.append(f'<div class="verdict {cls}"><div class="h">{name}</div><div class="r">{esc(reason)}</div>'
                   '<div class="n">تقدير مبدئي بناءً على ما ذكرته، وليس حكماً قضائياً.</div></div>')
    if r.get("summary"):
        out.append(f'<div class="summary">{esc(r["summary"])}</div>')
    for gap in turn.gaps:
        out.append(f'<p class="note">ملاحظة: {esc(gap)}</p>')
    facts = [f for f in r.get("facts") or [] if isinstance(f, dict) and f.get("question")]
    if facts:
        out.append(fact_rows(facts, turn, library))
    limits = [d for d in r.get("deadlines") or [] if isinstance(d, dict) and d.get("clause")]
    if limits:
        out.append(deadline_items(limits))

    law = [p for p in r.get("law") or [] if isinstance(p, dict) and p.get("explain")]
    if law:
        rows = [_row(p["explain"], [_article_gloss(library, turn, ref, p.get("general_knowledge"))
                                    for ref in p.get("articles") or [] if isinstance(ref, dict)]) for p in law]
        out.append('<div class="sec"><h3>ما يقوله النظام</h3>' + "".join(rows) + "</div>")
    courts = [p for p in r.get("courts") or [] if isinstance(p, dict) and p.get("explain")]
    if courts:
        rows = []
        for p in courts:
            gl = [_judgment_gloss(refs[n], n) for n in p.get("judgments") or [] if isinstance(n, int) and n in refs]
            if not gl:  # no attached ruling behind it: say so instead of leaving it unsourced
                gl = ['<div class="gl"><span class="src gk">من المعرفة العامة، دون حكم مرفق يمكن التحقق منه</span></div>']
            rows.append(_row(p["explain"], gl))
        out.append('<div class="sec"><h3>ما قضت به المحاكم في حالات مشابهة</h3>' + "".join(rows) + "</div>")
    sums = [c for c in r.get("calculations") or [] if isinstance(c, dict) and c.get("item")]
    if sums:
        items = "".join(f'<div class="calc"><div class="ci">{esc(c["item"])}</div><div class="cm">{esc(c.get("method"))}</div>'
                        f'<div class="cr">{esc(c.get("result"))}</div></div>' for c in sums)
        out.append(f'<div class="sec"><h3>الحساب</h3>{items}</div>')
    unknowns = [u for u in r.get("unknowns") or [] if isinstance(u, dict) and u.get("fact")]
    if unknowns:
        items = "".join(f'<div class="unk"><b>{esc(u["fact"])}</b> {esc(u.get("effect"))}</div>' for u in unknowns)
        out.append(f'<div class="sec"><h3>أمور لم تتضح بعد وتغيّر النتيجة</h3>{items}</div>')
    todo = [s for s in r.get("steps") or [] if isinstance(s, dict) and s.get("action")]
    if todo:
        items = "".join(f'<li><span class="a">{esc(s["action"])}</span>'
                        + (f'<span class="d">{esc(s["detail"])}</span>' if s.get("detail") else "")
                        + (f'<span class="dl">المدة: {esc(s["deadline"])}</span>' if s.get("deadline") else "")
                        + "</li>" for s in todo)
        out.append(f'<div class="sec"><h3>ماذا تفعل الآن</h3><ol class="todo">{items}</ol></div>')
    plus = [s for s in r.get("strengths") or [] if s]
    minus = [s for s in r.get("weaknesses") or [] if s]
    if plus or minus:
        col = lambda cls, h, xs: (f'<div class="sec {cls}"><h3>{h}</h3><ul>' + "".join(f"<li>{esc(x)}</li>" for x in xs)
                                  + "</ul></div>") if xs else ""
        out.append('<div class="two">' + col("plus", "ما يقوّي موقفك", plus) + col("minus", "ما يضعفه", minus) + "</div>")
    docs = [d for d in r.get("documents") or [] if d]
    if docs:
        out.append('<div class="sec"><h3>مستندات تجمعها</h3><ul class="docs">'
                   + "".join(f"<li>{esc(d)}</li>" for d in docs) + "</ul></div>")
    if r.get("lawyer"):
        out.append(f'<div class="lawyer-when">{esc(r["lawyer"])}</div>')
    if partial:
        out.append('<div class="writing">يكتب ميزان بقية الورقة…</div>')
    elif from_library:
        out.append('<div class="foot">هذه الورقة تجمع نصوصاً من مكتبة ميزان ولا تتضمن تحليلاً لوقائعك، وليست حكماً قضائياً '
                   'ولا تغني عن محامٍ مرخص.' + sources_block(turn, open_=not facts) + "</div>")
    else:
        out.append('<div class="foot">هذه الورقة توجيه مبدئي مبني على ما ذكرته وعلى المواد والأحكام المرفقة بها، '
                   'وليست حكماً قضائياً، ولا تغني عن محامٍ مرخص يطلع على مستنداتك.' + sources_block(turn) + "</div>")
    return '<div class="paper">' + "".join(out) + "</div>"


def search_only_paper(turn, area_label="", facts=None, topic="", library=None):
    """No analysis available (no API key): a preliminary paper built from the library alone. For a
    question-bank topic: each fact the ruling turns on, the person's answer and why it matters, with its
    articles in the margin; the time limits in those articles; the related rulings. Otherwise the sources."""
    meta = [f"<span>التاريخ <b>{arabic_date()}</b></span>"]
    if area_label:
        meta.append(f"<span>المجال <b>{esc(area_label)}</b></span>")
    if turn.city:
        meta.append(f"<span>المدينة <b>{esc(turn.city)}</b></span>")
    out = ['<div class="kind">ورقة مبدئية من مكتبة ميزان</div>', f"<h2>{esc(topic or 'مسألتك')}</h2>",
           f'<div class="meta">{"".join(meta)}</div>']
    facts = facts or []
    if facts:
        out.append('<div class="summary">التحليل الآلي لوقائعك متوقف الآن، فلم تُكتب لك خلاصة أو تقدير لموقفك. '
                   'جمعت لك هنا من مكتبة ميزان ما يتوقف عليه الحكم في مسألتك، وإجاباتك عنه، ونص المادة التي يستند '
                   'إليها كل أمر، والمدد التي يجب ألا تفوتك.</div>')
    else:
        found = bool(turn.articles or turn.hits)
        out.append('<div class="summary">' + ("التحليل الآلي لوقائعك متوقف الآن. هذه المواد النظامية والأحكام المتصلة بمسألتك "
                                              "في مكتبة ميزان." if found else
                                              "التحليل الآلي لوقائعك متوقف الآن، ولم أجد في مكتبة ميزان مواد أو أحكاماً "
                                              "متصلة بمسألتك بعد.") + "</div>")
    for gap in turn.gaps:
        out.append(f'<p class="note">ملاحظة: {esc(gap)}</p>')
    if facts:
        out.append(fact_rows(facts, turn, library))
        limits = la.deadlines(turn)
        if limits:
            out.append(deadline_items([{"law": a["law"], "number": a["number"], "clause": c} for a, c in limits]))
        if turn.hits:
            items = "".join(f'<div class="unk"><b>[{ref}] {esc(c["title"])}</b> {esc(c.get("summary"))}</div>'
                            for ref, c, _ in turn.hits)
            out.append(f'<div class="sec"><h3>أحكام في قضايا مشابهة</h3>{items}</div>')
        out.append('<div class="lawyer-when">لتحليل كامل لوقائعك وخطوات مفصلة لقضيتك، يمكنك عرضها على أحد محامي '
                   'ميزان المقترحين أدناه.</div>')
    out.append('<div class="foot">هذه الورقة تجمع نصوصاً من مكتبة ميزان ولا تتضمن تحليلاً لوقائعك، وليست حكماً قضائياً '
               'ولا تغني عن محامٍ مرخص.' + sources_block(turn, open_=not facts) + "</div>")
    return '<div class="paper">' + "".join(out) + "</div>"


def progress(turn, stage):
    """While the paper is being written: what has been done, from the case's own numbers."""
    n_a, n_j = len(turn.articles), len(turn.hits)
    items = [("done", "قرأ ميزان وقائع قضيتك وإجاباتك"),
             ("done", f"جمع {n_a} {'مواد' if 2 < n_a < 11 else 'مادة'} من الأنظمة المتصلة بمسألتك" if n_a else
              "بحث في الأنظمة المتاحة في مكتبته"),
             ("done", f"وجد {n_j} {'أحكام' if 2 < n_j < 11 else 'حكماً' if n_j > 10 else 'حكم'} في قضايا مشابهة" if n_j else
              "بحث في الأحكام القضائية المتاحة"),
             ("now", "يحلل مسألتك ويكتب ورقتك" if stage == "thinking" else "يكتب ورقتك")]
    lis = "".join(f'<li class="{c}">{esc(t)}</li>' for c, t in items)
    return f'<div class="progress"><div class="h">يعدّ ميزان ورقتك الاستشارية</div><ul>{lis}</ul></div>'


def lawyer_cards(picks, area_label, city, examples=False):
    if not picks:
        return ""
    sub = f"مختصون في {esc(area_label)}" + (f"، والأقرب إلى {esc(city)} أولاً" if city else "") + "، مرتبون حسب التقييم والخبرة."
    cards = []
    for x in picks:
        rows = []
        if x.get("specialties"):
            rows.append(("التخصص", "، ".join(la.AREAS.get(s, (s,))[0] for s in x["specialties"] if s != "general")))
        if x.get("cities"):
            rows.append(("المدينة", "، ".join(x["cities"])))
        if x.get("years_experience"):
            rows.append(("الخبرة", f"{x['years_experience']} سنة"))
        if x.get("rating"):
            rows.append(("التقييم", f"{x['rating']} من 5"))
        if x.get("price_from"):
            rows.append(("الاستشارة", f"من {x['price_from']} ريال"))
        dl = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in rows)
        bio = f'<div class="bio">{esc(x["bio"])}</div>' if x.get("bio") else ""
        book = f'<a class="book" href="{esc(x["booking_url"])}" target="_blank">احجز استشارة</a>' if x.get("booking_url") else ""
        cards.append(f'<div class="card"><div class="nm">{esc(x["name"])}</div><dl>{dl}</dl>{bio}{book}</div>')
    return (f'<div class="lawyers"><h3>محامون من شبكة ميزان</h3><div class="sub">{sub}</div>'
            f'<div class="cards">{"".join(cards)}</div></div>')
