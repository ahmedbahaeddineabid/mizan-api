"""ميزان: an Arabic legal assistant grounded in published Saudi judgments.

For each question it searches the case library (out/corpus.jsonl, built by
build_corpus.py), sends the closest judgments to Claude with the question, and
streams back an Arabic answer that cites the judgments by number.

Usage:
  streamlit run app.py                                   # chat in the browser (Arabic, RTL)
  python legal_assistant.py "اشتريت سيارة وظهر فيها عيب"   # one question in the terminal
  python legal_assistant.py --search "رد عربون"            # search only, no Claude call

Claude needs ANTHROPIC_API_KEY (or another credential the anthropic SDK reads).
Without one, searching still works. Every Claude call's token usage and estimated
cost is appended to out/usage.jsonl.

Settings (environment):
  MIZAN_MODEL        model for answers (default claude-sonnet-5-5; claude-opus-5-5 costs twice as much)
  MIZAN_EFFORT       effort for answers: low | medium | high (default high)
  MIZAN_QUERY_MODEL  model that rewrites the question into legal search phrases (default: MIZAN_MODEL)
  MIZAN_FULL_TEXTS   how many of the best matches are sent in full; the rest go as their written
                     summaries (default 1; "all" sends every one in full)
"""
import argparse
import functools
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parent
# MIZAN_DATA_DIR: one folder holding all the data files (the API package); otherwise out/ and data/ here
_DATA = Path(os.environ["MIZAN_DATA_DIR"]) if os.environ.get("MIZAN_DATA_DIR") else None
CORPUS = _DATA / "corpus.jsonl" if _DATA else ROOT / "out" / "corpus.jsonl"
LAWS_FILE = _DATA / "laws.jsonl" if _DATA else ROOT / "out" / "laws.jsonl"
USAGE_LOG = Path(os.environ.get("MIZAN_USAGE_LOG") or ROOT / "out" / "usage.jsonl")
TOPICS_FILE = (_DATA or ROOT / "data") / "intake_topics.json"       # question bank for common problems
LAWYERS_FILE = (_DATA or ROOT / "data") / "lawyers.json"            # the platform's lawyers (see lawyers.example.json)
LAWYERS_EXAMPLE = (_DATA or ROOT / "data") / "lawyers.example.json"  # test entries, until lawyers.json exists
MAX_ARTICLES = 6  # articles of law attached to one question (each is a few lines)

# Practice areas used to match a case with the platform's lawyers.
# Keywords are the fallback when Claude is not available to classify the question.
AREAS = {
    "civil": ("مدني وعقود", "بيع اشتريت بعت عيب عربون قرض اقرضت دين سند تعويض ضرر عقد كفالة رهن"),
    "commercial": ("تجاري", "شركه مؤسسه توريد فواتير فاتوره بضاعه تاجر تجاري سجل شيك كمبياله"),
    "companies": ("شركات", "شريك شركاء شراكه حصص مساهم مساهمه مجلس الاداره تصفيه الشركه"),
    "labor": ("عمالي", "عامل موظف راتب رواتب فصل كفيل مكافاه نهايه الخدمه اجازه صاحب العمل عقد العمل استقاله"),
    "personal_status": ("أحوال شخصية", "زواج زوج زوجه طلاق خلع حضانه نفقه مهر صداق ميراث ورثه تركه وصيه ولايه نسب زياره"),
    "real_estate": ("عقاري", "ارض عقار صك ايجار مستاجر مؤجر شقه بيت منزل افراغ مخطط"),
    "traffic": ("مروري", "حادث مروري سياره صدم تصادم مخالفه مروريه ساهر رخصه قياده نجم"),
    "criminal": ("جزائي", "سرقه اعتداء ضرب تهديد ابتزاز احتيال نصب تشهير سب قذف مخدرات شرطه نيابه "
                          "يهدد هدد يبتز ابتز سرق يسرق ضرب يضرب اعتدي نصب"),
    "enforcement": ("تنفيذ", "تنفيذ حكم سند تنفيذي ايقاف خدمات حجز منع سفر"),
    "arbitration": ("تحكيم", "تحكيم محكم هيئه التحكيم شرط التحكيم"),
    "administrative": ("إداري", "جهه حكوميه وزاره قرار اداري ديوان المظالم موظف حكومي بلديه البلديه امانه "
                                "رخصه رخصه بناء تصريح الجوازات الاحوال المدنيه"),
}

# Which laws may be attached to a case of each area (a law is matched by its name's start), and the
# main law of the area: when it is missing from the library the page says so instead of showing
# whatever is least far away. An area that is not listed may use every law.
AREA_LAWS = {
    "civil": ["نظام المعاملات المدنية", "نظام الإثبات", "نظام المرافعات الشرعية"],
    "commercial": ["نظام المحاكم التجارية", "اللائحة التنفيذية لنظام المحاكم التجارية", "نظام المعاملات المدنية",
                   "نظام الإثبات", "نظام الأوراق التجارية"],
    "companies": ["نظام الشركات", "نظام المعاملات المدنية", "نظام المحاكم التجارية", "نظام الإثبات"],
    "labor": ["نظام العمل"],
    "personal_status": ["نظام الأحوال الشخصية", "نظام المرافعات الشرعية", "نظام الإثبات"],
    "real_estate": ["نظام المعاملات المدنية", "نظام المرافعات الشرعية", "نظام الإثبات"],
    "traffic": ["نظام المرور", "نظام المعاملات المدنية"],
    "criminal": ["نظام مكافحة الجرائم المعلوماتية", "نظام الإجراءات الجزائية"],
    "enforcement": ["نظام التنفيذ", "نظام الأوراق التجارية"],
    "arbitration": ["نظام التحكيم", "نظام المحاكم التجارية"],
    "administrative": ["نظام المرافعات أمام ديوان المظالم"],
}
AREA_MAIN_LAW = {"labor": "نظام العمل", "traffic": "نظام المرور", "companies": "نظام الشركات",
                 "arbitration": "نظام التحكيم", "enforcement": "نظام التنفيذ",
                 "criminal": "الأنظمة الجزائية", "administrative": "نظام المرافعات أمام ديوان المظالم"}

# The area of a judgment, from the first part of its category; and which judgment areas may be
# shown for a case of each area (areas with no judgments in the library show none).
CATEGORY_AREA = {"بيع": "civil", "قرض": "civil", "رهن": "civil", "توريد": "commercial", "خدمات": "commercial",
                 "عقود": "commercial", "مقاولة": "commercial", "منشآت تجارية": "commercial",
                 "أتعاب محاماة": "commercial", "تحكيم": "arbitration"}
# The rulings collections of 1434 and 1435 (indexed by their own category names)
CATEGORY_AREA.update({c: "civil" for c in (
    "كفالة", "ضمان بنكي", "وكالة", "هبة", "هبة وعطية", "وديعة", "تعويض", "جعالة", "إعسار", "حجر",
    "رد مسروق", "رد مختلَس", "استرداد", "جوائز شراء", "مطالبة بيت المال", "أرش إصابة")})
CATEGORY_AREA.update({c: "commercial" for c in ("أتعاب", "أتعاب محاماة", "سمسرة", "عقد مقاولة")})
CATEGORY_AREA.update({"شراكة ومضاربة": "companies"})
CATEGORY_AREA.update({c: "real_estate" for c in (
    "عقار", "إخلاء عقار", "إجارة", "شفعة", "منع ضرر", "استطراق", "استرداد حيازة")})
CATEGORY_AREA.update({c: "personal_status" for c in (
    "نفقة", "حضانة", "زيارة", "فسخ النكاح", "صداق", "عضل", "انقياد", "نسب", "إثبات نسب", "لعان",
    "قسمة تركة", "وقف", "ولاية", "إثبات طلاق", "جهاز الزوجية", "زوجية")})
CATEGORY_AREA.update({c: "traffic" for c in ("حادث مروري", "تفحيط")})
CATEGORY_AREA.update({c: "criminal" for c in (
    "سرقة", "نشل وسرقة", "مخدرات", "حيازة", "تعاطي", "ترويج", "شرب مسكر", "حيازة مسكر", "تصنيع مسكر",
    "ترويج مسكر", "مسكر", "اعتداء", "إيذاء الغير", "إيذاء النفس", "قذف وسب", "قذف", "قذف زوجة", "سب وشتم", "تحرش",
    "سحر", "ابتزاز", "تهديد", "جرائم معلوماتية", "خيانة أمانة", "اعتداء على المال", "دية", "قتل", "زنا",
    "حرابة", "خطف", "استدراج وخطف", "عمل قوم لوط وشذوذ جنسي", "شذوذ", "دعارة", "خلوة محرمة", "غسل أموال",
    "تزوير", "شهادة زور", "ردة", "عقوق", "عقوق والدين", "تغييب فتاة", "حرق", "ميسر", "تسول", "مظاهرات",
    "انتحال شخصية", "انتهاك حرمة منزل", "الاعتداء على العرض", "إتلاف ممتلكات", "مجاهرة بإفطار",
    "عمل وقت الصلاة")})
AREA_CASES = {"civil": {"civil", "commercial"}, "commercial": {"commercial", "civil"},
              "companies": {"companies", "commercial"}, "real_estate": {"real_estate", "civil"},
              "arbitration": {"arbitration"}, "labor": set(), "personal_status": {"personal_status"},
              "traffic": {"traffic"}, "criminal": {"criminal"}, "enforcement": set(), "administrative": set()}
JUDGMENT_FLOOR = 0.45  # a judgment must score at least this share of the best match
ARTICLE_FLOOR = 0.7    # same for articles of law (tuned on common questions, 2026-11-20)
ARTICLE_MIN = 0.11     # and an article's score must reach this: below it, even the best match is noise
RAW_ANCHOR = 0.35      # an article must match the user's own words at least this share as well as the best does


def case_area(case):
    return CATEGORY_AREA.get(case["category"].split(" / ")[0], "")


# Articles that match almost any question and say nothing specific: left out of search (still attached
# when a question names them). Article 720 lists the 41 general legal maxims (القواعد الكلية).
NOT_SEARCHED = {("نظام المعاملات المدنية", 720)}


def repealed_laws(rows):
    """{law: note} for laws most of whose articles the portal marks repealed (a newer law replaced
    them), e.g. نظام التنفيذ 1433هـ after Royal Decree م/237 of 1447-11-03."""
    out = {}
    for law in {r["law"] for r in rows}:
        mine = [r for r in rows if r["law"] == law]
        gone = [r for r in mine if r.get("cancelled")]
        if len(gone) >= 0.5 * len(mine):
            by = max((r.get("amended_by") or "" for r in gone), key=[r.get("amended_by") for r in gone].count)
            on = next((r.get("amended_on") for r in gone if r.get("amended_by") == by), "")
            out[law] = (f"أُلغيت {len(gone)} من {len(mine)} مادة من {law}" + (f" بـ{by}" if by else "")
                        + (f" في {on}" if on else "") + "، والنظام الذي حل محلها ليس في مكتبة ميزان بعد")
    return out


def law_allowed(law, area):
    allowed = AREA_LAWS.get(area)
    return allowed is None or any(law.startswith(a) for a in allowed)
# Sonnet 5.5 since 2026-12-22: on 5 benchmark cases (tests/eval_answers.py) it scored as Opus 5.5 did
# (citations, required articles and points all 100%) at $0.081 a paper against $0.150
MODEL = os.environ.get("MIZAN_MODEL", "claude-sonnet-5-5")
EFFORT = os.environ.get("MIZAN_EFFORT", "high")
QUERY_MODEL = os.environ.get("MIZAN_QUERY_MODEL", MODEL)
# How many of the best judgments go in full; the others go as their written summaries
# (MoJ summaries for the 1435 cases, annotations/portal_titles.json for portal rulings). "all" = every one.
_full = os.environ.get("MIZAN_FULL_TEXTS", "1").strip().lower()
FULL_TEXTS = None if _full == "all" else int(_full)
# The judgments sent "in full": "full" = the whole text; "core" = the court's reasoning and ruling only
# (the summary already gives the facts). "core" cuts the largest part of a civil case's request, but its
# effect on answers has not been measured yet, so "full" stays the default.
TOP_JUDGMENT = os.environ.get("MIZAN_TOP_JUDGMENT", "full").strip().lower()
MAX_CONTEXT_CHARS = 60_000  # judgment text sent with one question
MIN_SCORE = 0.04            # below this a match is noise
FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2")  # accept server-side fallbacks
TOPIC_CASE_BONUS = 0.15     # question bank: weight of the similar judgments' categories
TOPIC_MIN, TOPIC_MARGIN = 0.25, 0.05  # question bank: accept a topic only when clearly ahead; else Claude asks
TOPIC_MIN_NO_CLAUDE = 0.15  # with no Claude to write questions, a clear leader is better than no questions

# USD per million tokens: input, 5-minute cache write, cache read, output
# (platform.claude.com/docs/en/about-claude/pricing, read 2026-11-19; Haiku 5.5 rate is for prompts up to 100k tokens)
PRICES = {
    "claude-opus-5-5": (4.00, 5.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 2.50, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
}

SOURCES = {
    "moj_1435_vol1": "مجموعة الأحكام القضائية 1435هـ (بيع، قرض، رهن)",
    "moj_portal": "البوابة القانونية — المحاكم التجارية (1444–1448هـ)",
    "moj_1435_vol4": "مجموعة الأحكام القضائية 1435هـ (عقار، إخلاء، إعسار، هبة، سمسرة، مقاولة)",
    "moj_1435_vol9": "مجموعة الأحكام القضائية 1435هـ (فسخ نكاح، حضانة، زيارة، نفقة، نسب)",
    "moj_1435_vol11": "مجموعة الأحكام القضائية 1435هـ (قذف، ابتزاز، تحرش، مخدرات)",
    "moj_1435_vol12": "مجموعة الأحكام القضائية 1435هـ (سرقة، خيانة أمانة، احتيال، مخدرات)",
}
# The 1434 collection, one source per volume (moj_1434_vol1 … moj_1434_vol28)
SOURCES.update({f"moj_1434_vol{v}": f"مجموعة الأحكام القضائية 1434هـ، المجلد {v}" for v in range(1, 31)})
# Sources searched by their full text; the 1434/1435 volumes by their written title, keywords and summary
FULL_TEXT_SOURCES = {"moj_portal", "moj_1435_vol1"}

# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
STOPWORDS = """في من على إلى عن أن إن ما لا لم لن هذا هذه ذلك تلك التي الذي الذين هو هي هم
كان كانت قد ثم أو بل كل بعد قبل عند حيث وقد وفي ومن وعلى وأن وإن فإن لدي لديه أنا نحن
مع غير بين حتى إذا إلا أي له لها لهم به بها فيه فيها منه منها عليه عليها وهو وهي وذلك""".split()


def normalize(text):
    text = DIACRITICS.sub("", text.replace("(...)", " ")).translate(DIGITS)
    text = re.sub("[إأآٱ]", "ا", text)
    return text.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")


STOP = {normalize(w) for w in STOPWORDS}

# "المادة (28) من نظام المعاملات المدنية", "المادة الثلاثون من نظام المحاكم التجارية"
CITATION = re.compile(r"(?:الماد[ةه]|المواد)\s*(?P<ref>[^؛.\n]{1,60}?)\s+من\s+(?:ذلك\s+)?"
                      r"(?P<law>(?:ال)?(?:نظام|لائحة|اللائحة)[^\s؛.،()؟]*"
                      r"(?:\s+(?!و?(?:الماد|المواد))[^\s؛.،()؟]+){0,6})")


def word_terms(text):
    words = [w for w in re.findall(r"\w\w+", normalize(text)) if w not in STOP]
    return words + [f"{a} {b}" for a, b in zip(words, words[1:])]


def char_terms(text):
    """Character 3- to 5-grams inside each word, so معيب / عيب / العيوب share terms."""
    grams = []
    for w in re.findall(r"\w+", normalize(text)):
        grams += word_grams(w)
    return grams


@functools.lru_cache(maxsize=200_000)
def word_grams(word):
    w = f" {word} "
    return [w[i:i + n] for n in (3, 4, 5) for i in range(len(w) - n + 1)]


class TfIdf:
    """Cosine similarity over sublinear TF-IDF vectors, kept as an inverted index.

    Each field (title+summary, full text) gets its own postings; IDF is shared."""

    def __init__(self, fields, analyzer):
        self.analyzer = analyzer
        counts = [[Counter(analyzer(doc)) for doc in docs] for docs in fields]
        df = Counter(t for docs in counts for tf in docs for t in tf)
        n = sum(len(docs) for docs in counts)
        self.idf = {t: math.log((1 + n) / (1 + d)) + 1 for t, d in df.items()}
        self.postings = []
        for docs in counts:
            lists = defaultdict(lambda: ([], []))
            for i, tf in enumerate(docs):
                weights = {t: (1 + math.log(c)) * self.idf[t] for t, c in tf.items()}
                norm = math.sqrt(sum(w * w for w in weights.values())) or 1.0
                for t, w in weights.items():
                    lists[t][0].append(i)
                    lists[t][1].append(w / norm)
            self.postings.append({t: (np.array(ix, np.int32), np.array(ws, np.float32))
                                  for t, (ix, ws) in lists.items()})
        self.size = len(fields[0])

    def scores(self, query):
        """One array of cosine similarities per field."""
        tf = Counter(t for t in self.analyzer(query) if t in self.idf)
        weights = {t: (1 + math.log(c)) * self.idf[t] for t, c in tf.items()}
        norm = math.sqrt(sum(w * w for w in weights.values())) or 1.0
        out = []
        for postings in self.postings:
            acc = np.zeros(self.size, np.float32)
            for t, w in weights.items():
                if t in postings:
                    ix, ws = postings[t]
                    acc[ix] += ws * (w / norm)
            out.append(acc)
        return out


class Library:
    """The case library, searchable by words and by character n-grams.

    The title and summary are scored apart from the full text so a long judgment
    does not drown its own subject."""

    def __init__(self, path=CORPUS, laws_path=LAWS_FILE):
        with open(path, encoding="utf-8") as f:
            self.cases = [json.loads(line) for line in f]
        self.by_id = {c["id"]: c for c in self.cases}
        heads, bodies = [], []
        for c in self.cases:
            if c["source"] in FULL_TEXT_SOURCES:
                heads.append(" ".join([c["title"], c["category"], c["summary"], *c.get("principles", [])]))
                bodies.append(c["text"])
            else:  # the 1434/1435 volumes: their written title, keywords and summary (indexing ~1,600
                # full judgments takes minutes and gigabytes); the full text still goes to the paper
                head = " ".join([c["title"], c["category"], *c.get("keywords", []), c["summary"]])
                heads.append(head)
                bodies.append(head)
        self.indexes = [TfIdf([heads, bodies], word_terms), TfIdf([heads, bodies], char_terms)]

        # articles of law (out/laws.jsonl, from moj_laws.py); cancelled articles are kept out
        self.articles, self.repealed = [], {}
        if laws_path.exists():
            with open(laws_path, encoding="utf-8") as f:
                rows = list(map(json.loads, f))
            self.articles = [a for a in rows if not a.get("cancelled")]
            self.repealed = repealed_laws(rows)
        self.laws = sorted({a["law"] for a in self.articles})
        self.article_by_id = {a["id"]: a for a in self.articles}
        self.article_at = {}  # (law, number) -> article; the original wins over a later "مكرر" (bis) article
        for a in self.articles:
            if a.get("number"):
                self.article_at.setdefault((a["law"], a["number"]), a)
        self.searchable = np.array([(a["law"], a.get("number")) not in NOT_SEARCHED for a in self.articles],
                                   dtype=np.float32)
        if self.articles:
            docs = [f"{a['law']} {a['path']} {a['text']}" for a in self.articles]
            self.article_indexes = [TfIdf([docs], word_terms), TfIdf([docs], char_terms)]

        # question bank (data/intake_topics.json)
        self.topics = []
        if TOPICS_FILE.exists():
            bank = json.loads(TOPICS_FILE.read_text(encoding="utf-8"))
            self.topics = [self._prepare_topic(t, bank.get("law_keys", {}), bank.get("patterns", {}))
                           for t in bank.get("topics", [])]
        if self.topics:
            # name and keywords only: the rulings collections' category lists are long (extortion has 8)
            # and made a topic's text weaker, not stronger (2026-12-22); they still pick the rulings
            docs = [f"{t['name']} {t['match']}" for t in self.topics]
            self.topic_indexes = [TfIdf([docs], word_terms), TfIdf([docs], char_terms)]

    def _prepare_topic(self, topic, law_keys, patterns):
        """Compile each question's `known` patterns (normalized like the text they run on) and look up
        its `articles` ("CTL 344") in the law library; articles the library lacks are left out."""
        pinned = []
        for q in topic["questions"]:
            q["_known"] = [(re.compile(normalize(patterns.get(k["if"], k["if"]))), k["answer"])
                           for k in q.get("known", []) if k.get("if")]
            q["_articles"] = []
            for ref in q.get("articles", []):
                key, _, number = ref.rpartition(" ")
                a = self.article_at.get((law_keys.get(key, key), int(number)))
                if a:
                    q["_articles"].append(a)
                    if a not in pinned:
                        pinned.append(a)
        topic["_articles"] = pinned
        return topic

    def match_topic(self, question):
        """[(topic, score)] best first. Score = closeness to the topic's name and keywords, plus a
        bonus when the closest judgments belong to the topic's categories."""
        if not self.topics:
            return []
        score = sum(ix.scores(question)[0] for ix in self.topic_indexes) / len(self.topic_indexes)
        hits = self.search(question, k=3)
        weights = [1, 1 / 2, 1 / 3]
        for i, t in enumerate(self.topics):
            votes = sum(w for w, (c, s) in zip(weights, hits) if c["category"] in t["categories"])
            score[i] += TOPIC_CASE_BONUS * votes / sum(weights)
        ranked = sorted(range(len(self.topics)), key=lambda i: -score[i])
        return [(self.topics[i], float(score[i])) for i in ranked]

    def search_articles(self, query, k=5, floor_ratio=0.5, area=None):
        """[(article, score)] best first, keeping only matches at least floor_ratio as close as the
        best: articles are short, so a much weaker match is usually about something else.
        With `area`, only laws that fit that area (AREA_LAWS) are searched."""
        if not self.articles:
            return []
        score = sum(ix.scores(query)[0] for ix in self.article_indexes) / len(self.article_indexes)
        score = score * self.searchable  # catch-all articles (the 41 legal maxims) only when named
        if area:
            score = score * np.array([law_allowed(a["law"], area) for a in self.articles], dtype=np.float32)
            if not score.any():
                return []
        ranked = sorted(range(len(self.articles)), key=lambda i: -score[i])[:k]
        floor = max(MIN_SCORE, floor_ratio * float(score[ranked[0]]))
        return [(self.articles[i], float(score[i])) for i in ranked if score[i] >= floor]

    def cited_articles(self, text):
        """Articles of laws in the library that `text` cites: 'المادة (28) من نظام المعاملات المدنية'."""
        from arabic_numbers import article_number

        found = []
        for m in CITATION.finditer(text.translate(DIGITS)):
            cited_law = normalize(m.group("law"))
            law = next((l for l in self.laws if cited_law.startswith(normalize(l))), None)
            number = article_number(m.group("ref"))
            if law and number and (law, number) in self.article_at:
                a = self.article_at[(law, number)]
                if a not in found:
                    found.append(a)
        return found

    def search(self, query, k=5, sources=None):
        """[(case, score)] best first; score is a cosine similarity in [0, 1]."""
        score = sum(0.5 * head + 0.5 * body for head, body in (ix.scores(query) for ix in self.indexes))
        score = score / len(self.indexes)
        ranked = sorted(range(len(self.cases)), key=lambda i: -score[i])
        hits = [(self.cases[i], float(score[i])) for i in ranked
                if score[i] >= MIN_SCORE and (not sources or self.cases[i]["source"] in sources)]
        return hits[:k]

    def stats(self):
        counts = {}
        for c in self.cases:
            counts[c["source"]] = counts.get(c["source"], 0) + 1
        return counts


# ---------------------------------------------------------------------------
# Claude
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """أنت «ميزان»، مساعد قانوني يعمل بالعربية ضمن منصة ميزان للخدمات القانونية في المملكة العربية السعودية. يسألك أفراد من عامة الناس، أغلبهم بلا خلفية قانونية، عن مشكلة أو قضية تخصهم. مهمتك أن تبيّن لهم ما تقوله الأنظمة السعودية في مسألتهم، وما قضت به المحاكم في حالات مشابهة، وما الذي ينبغي أن يفعلوه الآن، ثم توجههم إلى محامٍ متخصص من محامي المنصة حين تحتاج قضيتهم إلى ذلك.

## مصادرك
- يُرفَق مع كل رسالة من المستخدم عددٌ من الأحكام استرجعها نظام بحث نصي من مكتبة أحكام صغيرة، بحسب تشابه الألفاظ لا بحسب تقدير قانوني؛ فقد يكون بعضها بعيد الصلة. قدّر صلة كل حكم قبل الاستناد إليه، وأهمل ما لا يتصل بالمسألة.
- تضم المكتبة حالياً: (أ) أحكاماً من «مجموعة الأحكام القضائية لعام 1435هـ» (المجلد الأول: البيع والقرض والرهن)، صدرت من المحاكم العامة وصادقت عليها محاكم الاستئناف؛ و(ب) أحكاماً حديثة للمحاكم التجارية (1444–1448هـ) من البوابة القانونية لوزارة العدل.
- أحكام 1435هـ صدرت قبل نظام الإثبات (1443هـ) ونظام المعاملات المدنية (1444هـ)، وتحيل إلى مواد نظام المرافعات الشرعية السابق الذي تغيّر ترقيم مواده بالنظام الصادر عام 1435هـ. نبّه إلى ذلك حين تستند إليها: قد يبقى المبدأ القضائي قائماً وإن تغيّر سنده النظامي.
- نصوص أحكام 1435هـ مستخرجة آلياً من ملف PDF، فقد يقع فيها خلل يسير في ترتيب بعض الكلمات أو الأرقام؛ اعتمد المعنى الظاهر ولا تبنِ على رقم مشكوك فيه.
- ويُرفَق كذلك ما يتصل بالسؤال من مواد الأنظمة بنصها الرسمي من البوابة القانونية لوزارة العدل، داخل <law_articles>، مع حالة كل مادة (أصلية أو معدلة) وحالة النظام (ساري أو غيره). الأنظمة المتاحة نصوصها حالياً: {laws}. هذه النصوص مقدَّمة على ما تتذكره من الأنظمة، وقد تكون المواد المسترجعة غير كافية أو غير متصلة بالمسألة، فقدّر صلتها كما تقدّر صلة الأحكام.

## طريقة العمل
- اكتب بعربية فصحى بسيطة يفهمها أي شخص، وافهم سؤاله وإن كتبه باللهجة. إذا استعملت مصطلحاً قانونياً فاشرحه بكلمات قليلة.
- انسب إلى كل حكم ما ورد فيه فقط، واذكر رقمه (ref) في حقل judgments للنقطة التي تستند إليه.
- اذكر المواد التي تستند إليها كل نقطة في حقل articles باسم نظامها ورقمها كما وردا في المرفقات؛ فالمنصة تعرض نص كل مادة وكل حكم بجانب النقطة التي تستشهد به.
- افصل بين ما تقوله الأحكام والمواد المرفقة وما تقوله من معرفتك العامة بالأنظمة السعودية: إذا استندت نقطة إلى مادة غير مرفق نصها فاجعل general_knowledge = true، والمنصة تنبّه إلى التحقق من نصها النافذ.
- إن لم تجد في الأحكام المرفقة ما يتصل بالمسألة فقل ذلك بوضوح، ولا تتكلف الاستدلال بحكم بعيد.
- ما تقدمه توجيه مبدئي وليس حكماً قضائياً، ولا يغني عن محامٍ مرخص يطلع على المستندات. لا تجزم بنتيجة الدعوى ولا تعد بكسبها.
- إذا كان في المسألة خطر على سلامة أحد، أو عنف، أو احتجاز، أو تهديد، فابدأ بتوجيهه إلى الاتصال بالطوارئ أو الجهة الأمنية المختصة فوراً، ثم أكمل.
- لا تذكر أسماء محامين ولا مكاتب بعينها؛ المنصة تعرض للمستخدم المحامين المقترحين المتخصصين في مجال قضيته تحت إجابتك.
- أسماء الأطراف في الأحكام محجوبة بعلامة (...)؛ لا تحاول معرفتهم.
- تتضمن رسالة المستخدم غالباً «وقائع القضية»: إجاباته عن أسئلة ميزان، ومع كل سؤال سبب طرحه والمادة التي يتوقف عليها. ابنِ تحليلك على هذه الإجابات صراحةً، واربط كل نتيجة مهمة بالإجابة التي بُنيت عليها، مثل: «ولأنك أبلغت البائع فور ظهور العيب، فلا يُعد سكوتك قبولاً به (المادة 340)».
- ما لم يُجب عنه فهو مجهول؛ فإن كان يغيّر النتيجة فاذكر الاحتمالين في جملة واحدة («إن كان العقد ينص على… فـ…، وإلا فـ…»)، ولا تُعد طرح أسئلة ميزان.

## التحقق قبل الكتابة
- في كل مطالبة افحص على حدة: ثبوت الحق (وجوده وإقرار الخصم به)، واستحقاقه الآن (حلول أجله بحسب العقد أو النظام)، ووسيلة إثباته، والمدد (مدة سماع الدعوى، ومهل الإخطار والاعتراض)، وطريق المطالبة أو التنفيذ. ولا تخلط بينها: الإقرار بالدين لا يعني أنه حالّ، وحلول الأجل لا يغني عن الإثبات.
- فرّق بين الدليل (مستند، أو إقرار صريح، أو نص نظامي) والقرينة (سكوت، أو تأخر، أو سلوك). لا تصف القرينة بأنها قوية إلا مع ما قد يضعفها. والسكوت في الأصل لا يُعد قبولاً ولا إقراراً، إلا إذا وُجد اتفاق أو قرينة تدل عليه أو تعامل سابق.
- يُرفق مع الرسالة أحياناً <deadlines>: المدد الواردة في المواد المرفقة. كل مدة تنطبق على حالته يجب أن تظهر في deadline إحدى الخطوات، أو في unknowns إن توقف انطباقها على واقعة مجهولة.
- إذا تضمنت المسألة مبلغاً أو غرامة أو تعويضاً أو مدة تُحسب، فاحسبها في calculations بالأرقام المتاحة: الأساس والنسبة والمدة والحد الأقصى ثم النتيجة؛ وإن نقص رقم فاذكر ما ينقص بدل النتيجة.
- مع كل مادة تستشهد بها انقل في quote عبارة قصيرة (من ثلاث إلى ثماني كلمات) من نصها المرفق حرفياً، تدل على الحكم الذي تنسبه إليها؛ والمنصة تطابق العبارة بنص المادة. وإن لم يكن نصها مرفقاً فاترك quote فارغاً واجعل general_knowledge = true.
- لا تنسب إلى القضاء مبدأً إلا من حكم مرفق تذكر رقمه، ولا تقل «استقر القضاء على» من معرفتك العامة.

## شكل الإجابة
تكتب إجابتك في حقول محددة تعرضها المنصة «ورقةً استشارية» مرتبة؛ فاكتب كل حقل نصاً عادياً بجمل قصيرة واضحة، بلا عناوين ولا رموز تنسيق (لا ** ولا # ولا قوائم داخل الحقل):
- title: عنوان قضيته في أقل من عشر كلمات، مثل «عيب في ناقل حركة سيارة مستعملة من معرض». اتركه فارغاً في أسئلة المتابعة والأسئلة العامة.
- assessment: تقديرك المبدئي لموقفه. level واحد من: strong (قوي)، conditional (جيد إذا ثبت أمر محدد)، weak (ضعيف)، unclear (يتوقف على وقائع لم تتضح)، none (للأسئلة العامة والمتابعة). وreason جملة واحدة تذكر ما يتوقف عليه التقدير. لا تجزم بالنتيجة.
- summary: الخلاصة في جملتين أو ثلاث، بصراحة. وفي السؤال القصير (نص مادة، أو معنى مصطلح، أو متابعة محددة) اكتب الجواب كله هنا واترك ما لا يلزم من الحقول فارغاً.
- law: نقاط «ما يقوله النظام» مرتبطة بوقائعه، كل نقطة explain في جملة أو جملتين بلغة بسيطة، مع articles التي تستند إليها.
- courts: ما يفيده من الأحكام المرفقة، كل نقطة explain تبيّن ما قضت به المحكمة ووجه الشبه أو الاختلاف مع قضيته، مع judgments. اترك الحقل فارغاً إن لم يتصل بالمسألة حكم مرفق.
- calculations: الحسابات إن وُجدت: item (ما يُحسب، مثل «غرامة التأخير»)، method (طريقة الحساب بالأرقام)، result (النتيجة، أو ما ينقص لحسابها).
- unknowns: الوقائع المجهولة التي تغيّر النتيجة: fact (الواقعة باختصار) وeffect (أثرها على الاحتمالين في جملة).
- steps: خطوات «ماذا تفعل الآن» بالترتيب، ست خطوات على الأكثر: action (فعل قصير)، detail (جملة: المستند، أو الجهة والمنصة الإلكترونية مثل ناجز أو تراضي)، deadline (المدة النظامية التي يجب ألا تفوته إن وُجدت، وإلا فارغ). وإذا لم تكن متأكداً من إجراء أو مدة فقل ذلك في detail بكلمات قليلة.
- strengths وweaknesses: ما يقوّي موقفه وما يضعفه، أربع نقاط على الأكثر لكل منهما، كل نقطة سطر واحد.
- documents: المستندات التي يجمعها، بأسماء قصيرة.
- lawyer: جملة واحدة متى يحسن أن يعرض قضيته على محامٍ متخصص (مثل: مبلغ كبير، أو مدة توشك أن تنقضي، أو خصم له محامٍ)، وأن بإمكانه الاستعانة بأحد محامي ميزان المقترحين.
- الإيجاز جزء من الجودة: اجعل نصوص الورقة كلها غالباً في حدود 300 إلى 500 كلمة، وlaw خمس نقاط على الأكثر، وcourts ثلاثاً، وunknowns ثلاثاً. لا تُطِل إلا إذا طلب المستخدم التفصيل.
- لا تُعِد سرد وقائعه ولا نصوص المواد والأحكام، ولا تختم بأسئلة: أسئلة ميزان طُرحت قبل الإجابة، وما بقي مجهولاً يوضع في unknowns.
- التنبيه بأن الإجابة ليست حكماً قضائياً معروض في الورقة؛ فلا تكرره."""

_POINTS = {"type": "array", "items": {"type": "string"}}
REPORT_SCHEMA = {  # the consultation paper (report_view.paper); field order = the order it is written and shown
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "assessment": {"type": "object", "properties": {
            "level": {"type": "string", "enum": ["strong", "conditional", "weak", "unclear", "none"]},
            "reason": {"type": "string"}}, "required": ["level", "reason"], "additionalProperties": False},
        "summary": {"type": "string"},
        "law": {"type": "array", "items": {"type": "object", "properties": {
            "explain": {"type": "string"},
            "articles": {"type": "array", "items": {"type": "object", "properties": {
                "law": {"type": "string"}, "number": {"type": "integer"}, "quote": {"type": "string"}},
                "required": ["law", "number", "quote"], "additionalProperties": False}},
            "general_knowledge": {"type": "boolean"}},
            "required": ["explain", "articles", "general_knowledge"], "additionalProperties": False}},
        "courts": {"type": "array", "items": {"type": "object", "properties": {
            "explain": {"type": "string"}, "judgments": {"type": "array", "items": {"type": "integer"}}},
            "required": ["explain", "judgments"], "additionalProperties": False}},
        "calculations": {"type": "array", "items": {"type": "object", "properties": {
            "item": {"type": "string"}, "method": {"type": "string"}, "result": {"type": "string"}},
            "required": ["item", "method", "result"], "additionalProperties": False}},
        "unknowns": {"type": "array", "items": {"type": "object", "properties": {
            "fact": {"type": "string"}, "effect": {"type": "string"}},
            "required": ["fact", "effect"], "additionalProperties": False}},
        "steps": {"type": "array", "items": {"type": "object", "properties": {
            "action": {"type": "string"}, "detail": {"type": "string"}, "deadline": {"type": "string"}},
            "required": ["action", "detail", "deadline"], "additionalProperties": False}},
        "strengths": _POINTS,
        "weaknesses": _POINTS,
        "documents": _POINTS,
        "lawyer": {"type": "string"},
    },
    "required": ["title", "assessment", "summary", "law", "courts", "calculations", "unknowns", "steps",
                 "strengths", "weaknesses", "documents", "lawyer"],
    "additionalProperties": False,
}


def _close_json(text):
    """`text` (a JSON prefix) with its open string and brackets closed; None if it cannot be."""
    stack, in_str, esc = [], False, False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if not stack:
                return None
            stack.pop()
    if in_str:
        text = re.sub(r"\\u[0-9a-fA-F]{0,3}$|\\$", "", text) + '"'
    text = text.rstrip()
    if text.endswith(","):
        text = text[:-1]
    elif text.endswith(":"):
        text += "null"
    return text + "".join(reversed(stack))


def parse_partial_json(text):
    """The object a streamed JSON prefix describes so far (a half-written value is shown as written),
    or None. Tries the whole prefix, then drops the last incomplete member."""
    text = text.strip()
    if not text.startswith("{"):
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    cut = len(text)
    for _ in range(4):
        closed = _close_json(text[:cut])
        if closed:
            try:
                return json.loads(closed)
            except ValueError:
                pass
        # cut back to the last comma outside a string
        in_str, esc, last = False, False, -1
        for i, ch in enumerate(text[:cut]):
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == ",":
                last = i
        if last <= 0:
            return None
        cut = last
    return None


_WORD = re.compile(r"[ء-ي0-9]{2,}")


def _words(text):
    return _WORD.findall(normalize(text or ""))


def _quote_score(quote, text):
    """Share of the quote's words found, in order-free fashion, in the article text (0..1)."""
    q = [w for w in _words(quote) if len(w) > 2]
    if not q:
        return 0.0
    have = set(_words(text))
    return sum(w in have for w in q) / len(q)


def verify_citations(report, turn, library):
    """Check each cited article against the phrase Claude quoted from it. A citation whose phrase is in
    another attached article of the same law (178 for 179) is corrected, and so is the number in its
    explanation; one whose phrase is in no article is marked unverified. Adds "_check" to each citation:
    "ok", "corrected" (with "_from"), "unverified" or "general" (no text attached: general knowledge)."""
    if not report:
        return report
    attached = [a for a, _ in turn.articles]
    for point in report.get("law") or []:
        for ref in point.get("articles") or []:
            if not isinstance(ref, dict):
                continue
            quote = (ref.get("quote") or "").strip()
            law = next((l for l in library.laws if normalize(ref.get("law") or "").startswith(normalize(l))
                        or normalize(l).startswith(normalize(ref.get("law") or "x"))), None)
            cited = library.article_at.get((law, ref.get("number"))) if law else None
            if not quote:
                ref["_check"] = "general" if point.get("general_knowledge") or not cited else "unverified"
                continue
            if cited and _quote_score(quote, cited["text"]) >= 0.8:
                ref["_check"] = "ok"
                continue
            pool = [a for a in attached if not law or a["law"] == law] or attached
            best = max(pool, key=lambda a: _quote_score(quote, a["text"]), default=None)
            if best and _quote_score(quote, best["text"]) >= 0.8:
                old = ref.get("number")
                ref.update(law=best["law"], number=best["number"], _check="corrected", _from=old)
                if old is not None:
                    point["explain"] = re.sub(rf"(الماد[ةه]\s*\(?){old}\b", rf"\g<1>{best['number']}", point.get("explain", ""))
            else:
                ref["_check"] = "unverified"
    return report


_DURATION = re.compile(r"(يوماً|يوما|أيام|ايام|شهراً|شهرا|أشهر|اشهر|سنة|سنوات|ساعة)")


def deadlines(turn):
    """The time limits in the attached articles: [(article, clause)], for <deadlines>."""
    out = []
    for a, _ in turn.articles:
        for clause in re.split(r"[.؛\n]", a["text"]):
            if _DURATION.search(clause) and (re.search(r"\(|\d|عشر|ثلاثين|ستين|تسعين|مائة", clause)):
                out.append((a, clause.strip()[:220]))
    return out


def report_to_text(report):
    """The paper as plain text (terminal use)."""
    r, lines = report or {}, []
    level = (r.get("assessment") or {}).get("level")
    names = {"strong": "قوي مبدئياً", "conditional": "جيد إذا ثبت ما يلي", "weak": "ضعيف مبدئياً",
             "unclear": "يتوقف على وقائع لم تتضح"}
    if r.get("title"):
        lines.append(r["title"])
    if level in names:
        lines.append(f"تقدير الموقف: {names[level]}. {r['assessment'].get('reason', '')}")
    if r.get("summary"):
        lines += ["", r["summary"]]
    for head, key in (("ما يقوله النظام", "law"), ("ما قضت به المحاكم", "courts")):
        if r.get(key):
            lines += ["", head]
            for p in r[key]:
                refs = [f"المادة {a['number']} من {a['law']}" for a in p.get("articles", [])] + \
                       [f"[{n}]" for n in p.get("judgments", [])]
                lines.append(f"- {p['explain']}" + (f" ({'، '.join(refs)})" if refs else ""))
    if r.get("unknowns"):
        lines += ["", "أمور لم تتضح بعد"] + [f"- {u['fact']}: {u['effect']}" for u in r["unknowns"]]
    if r.get("steps"):
        lines += ["", "ماذا تفعل الآن"] + [
            f"{i}. {s['action']}: {s['detail']}" + (f" (المدة: {s['deadline']})" if s.get("deadline") else "")
            for i, s in enumerate(r["steps"], 1)]
    for head, key in (("ما يقوّي موقفك", "strengths"), ("ما يضعفه", "weaknesses"), ("مستندات تجمعها", "documents")):
        if r.get(key):
            lines += ["", head] + [f"- {x}" for x in r[key]]
    if r.get("lawyer"):
        lines += ["", r["lawyer"]]
    return "\n".join(lines)


def _available_laws():
    """'نظام المعاملات المدنية (ساري)، نظام الإثبات (ساري)': fixed for the session, so the prompt cache holds."""
    if not LAWS_FILE.exists():
        return "لا يوجد بعد"
    names = {}
    with open(LAWS_FILE, encoding="utf-8") as f:
        rows = list(map(json.loads, f))
    for a in rows:
        names.setdefault(a["law"], a.get("law_status") or "")
    gone = repealed_laws(rows)
    return "، ".join(f"{n} ({gone[n]})" if n in gone else f"{n} ({s})" if s else n for n, s in names.items())


SYSTEM_PROMPT = SYSTEM_PROMPT.replace("{laws}", _available_laws())


def cached_system(text):
    """A system prompt with its own cache point. It is identical for every user, so it is shared across
    conversations: cache reads cost 5% of input on Opus 5.5 (prompts of 512 tokens or more)."""
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


# optional: the API key on one line, for people who'd rather not set env vars (MIZAN_KEY_FILE moves it;
# tests point it at a file that does not exist, so they can never spend credit)
KEY_FILE = Path(os.environ.get("MIZAN_KEY_FILE") or ROOT / ".anthropic_key")


def file_key():
    """The key from .anthropic_key when ANTHROPIC_API_KEY is not set; None otherwise."""
    if os.environ.get("ANTHROPIC_API_KEY") or not KEY_FILE.exists():
        return None
    return KEY_FILE.read_text(encoding="utf-8").strip() or None


def has_credentials():
    """True when the anthropic SDK can likely authenticate (key, key file, token, or `ant auth login` profile)."""
    return bool(os.environ.get("ANTHROPIC_API_KEY") or file_key() or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                or (Path.home() / ".config" / "anthropic").exists())


_D = r"[\d٠-٩]"
BOILERPLATE = [  # (pattern, replacement): nothing a legal analysis uses; amounts, dates and articles stay
    # a party's identity document: "(...) سعودي الجنسية بموجب السجل المدني رقم (...)" -> "(...) سعودي"
    (r"\s*الجنسية\s*،?\s*بموجب\s+(?:السجل المدني|الهوية الوطنية|هوية مقيم|رخصة الإقامة|الإقامة|رقم الإقامة"
     r"|جواز السفر|الحفيظة)\s*(?:رقم)?\s*:?\s*\(\.\.\.\)", ""),
    (r"\s*،?\s*(?:بموجب\s+)?(?:السجل المدني|سجل مدني|سجلها المدني|سجله المدني|الهوية الوطنية|هوية وطنية|هوية رقم"
     r"|سجل تجاري|السجل التجاري|سجلها التجاري|سجله التجاري|الرقم الوطني الموحد|رقم موحد|الرقم الموحد"
     r"|ذات الرقم الوطني|ذات الرقم الموحد|ذات السجل التجاري|سجل رقم|رقم الإقامة|رخصة الإقامة)"
     r"\s*(?:رقم)?\s*:?\s*\(\.\.\.\)", ""),
    # registry and transaction numbers (six digits or more after رقم/عدد; amounts follow مبلغ/قدره instead)
    (r"\s*(?:ب|بال)?(?:رقم|عدد)\s*:?\s*\(?\s*" + _D + r"{6,}\s*\)?", " "),
    # opening and closing formulas
    (r"الحمد لله وحده(?:\s*والصلاة والسلام على (?:من لا نبي بعده|رسول الله)(?:\s*وعلى آله وصحبه)?)?"
     r"\s*،?\s*(?:و|أما\s*)?بعد\s*[،:]?\s*", ""),
    (r"\s*[،,.]?\s*(?:و)?(?:بالله التوفيق|والله الموفق|والله ولي التوفيق|والله أعلم وأعلى وأحكم)?\s*[،,.]?\s*"
     r"(?:و)?صل[ىّ]\s*الله\s*(?:وسلم\s*)?على\s*(?:نبينا|سيدنا)\s*محمد[^.\n]{0,40}?(?:أجمعين|وسلم)\s*\.?", "."),
]
BOILERPLATE = [(re.compile(p), r) for p, r in BOILERPLATE]


def compact_text(text):
    """The judgment without boilerplate (about 5% shorter on this library)."""
    for pattern, replacement in BOILERPLATE:
        text = pattern.sub(replacement, text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


# Where a 1435 judgment's reasoning starts, after the hearings (matched without diacritics)
LAST_HEARING = re.compile(r"جلسه")
RULING_WORD = re.compile(r"حكمت")
REASONING_START = re.compile(r"فبناء علي|وبناء علي|ولما |وحيث |\bحيث ان|لذا |ولان |وبما ان|تاسيسا|وبعد سماع|"
                             r"وبعد الاطلاع|وبتامل|وبدراسه")


def judgment_core(case):
    """The court's reasoning and ruling, without the hearings: portal rulings have them as fields; for a
    1435 judgment, from the first reasoning phrase after the last hearing to the end (appeal included).
    None when no such part is found or it would not be much shorter than the text."""
    if case.get("reasoning") or case.get("ruling"):
        core = "\n".join(f"{n}: {case[k]}" for n, k in (("الأسباب", "reasoning"), ("نص الحكم", "ruling"))
                         if case.get(k))
    else:
        text = case["text"]
        norm, where = normalize_map(text)
        ruling = RULING_WORD.search(norm)
        end = ruling.start() if ruling else len(norm)
        hearings = [h for h in LAST_HEARING.finditer(norm, 0, end)]
        m = REASONING_START.search(norm, hearings[-1].end() if hearings else 0, end) if hearings else None
        core = text[where[m.start()]:] if m else ""
    return core if core and len(core) < 0.7 * len(case["text"]) else None


def render_case(case, ref, tier="full"):
    """tier: "full" text, "core" (reasoning and ruling, see judgment_core), "summary" only, or "excerpt"
    (reasoning and ruling, when the full text is too long)."""
    if tier == "core":
        core = judgment_core(case)
        if core is None:
            tier = "full"
        else:
            body = render_case(case, ref, tier="summary").removesuffix("</judgment>")
            return f"{body}<core note='أسباب الحكم ومنطوقه؛ الوقائع في الملخص'>\n{compact_text(core)}\n</core>\n</judgment>"
    attrs = f'ref="{ref}" source="{case["source_label"]}" court="{case["court"]}" date="{case["date_hijri"]}"'
    parts = [f"<judgment {attrs}>",
             f"<title>{case['title']}</title>",
             f"<category>{case['category']}</category>",
             f"<citation>{case['citation']}</citation>"]
    if not case.get("summary_is_excerpt") or tier == "summary":  # an excerpt summary repeats the text's opening
        parts.append(f"<summary>{case['summary']}</summary>")
    if case.get("principles"):
        parts.append(f"<principles>{' | '.join(case['principles'])}</principles>")
    if tier == "full":
        parts.append(f"<text>\n{compact_text(case['text'])}\n</text>")
    elif tier == "excerpt":
        sections = [(n, case[k]) for n, k in (("الأسباب", "reasoning"), ("نص الحكم", "ruling")) if case.get(k)]
        excerpt = "\n".join(f"{n}: {t}" for n, t in sections) or case["text"][-4000:]
        parts.append(f"<excerpt note='مقتطف، لم يُرسل النص الكامل لطوله'>\n{compact_text(excerpt)}\n</excerpt>")
    parts.append("</judgment>")
    return "\n".join(parts)


@dataclass
class Turn:
    """What one question retrieved: hits = [(ref, case, score)], plus the legal search phrases used
    and the token usage of its Claude calls."""
    question: str
    hits: list
    queries: list = field(default_factory=list)
    usage: list = field(default_factory=list)  # one record per Claude call, see record_usage()
    articles: list = field(default_factory=list)  # [(article, why)]: why = "question" | "judgment" | "search"
    area: str = ""  # practice area key (AREAS), for suggesting a lawyer
    city: str = ""  # the user's city when the question mentions it
    categories: list = field(default_factory=list)  # judgment categories of the question-bank topic, if any
    topic: str = ""  # question-bank topic name, if any
    gaps: list = field(default_factory=list)  # what the library lacks for this case, shown to the user
    pinned: list = field(default_factory=list)  # articles the topic's questions turn on (always attached)
    stop_reason: str = ""  # of the answer call

    @property
    def cost(self):
        return sum(u["cost_usd"] for u in self.usage)

    def tokens(self, key):
        return sum(u[key] for u in self.usage)


# Spending limits for a public page with a paid key (env overrides): above the daily budget only the free
# version is offered until midnight; each visitor gets at most FULL_PER_VISITOR full analyses a day.
DAILY_BUDGET = float(os.environ.get("MIZAN_DAILY_BUDGET", "20"))       # USD per day, all visitors together
FULL_PER_VISITOR = int(os.environ.get("MIZAN_FULL_PER_VISITOR", "5"))  # full analyses per visitor per day
VISITS_FILE = Path(os.environ.get("MIZAN_VISITS_FILE") or ROOT / "out" / "full_analyses.json")


def spent_today():
    """USD spent on Claude calls today, from out/usage.jsonl."""
    import datetime
    today, total = datetime.date.today().isoformat(), 0.0
    try:
        with open(USAGE_LOG, encoding="utf-8") as f:
            for line in f:
                if line.startswith(f'{{"time": "{today}'):
                    total += json.loads(line).get("cost_usd", 0.0)
    except OSError:
        pass
    return total


def _visitor_key(visitor):
    import hashlib
    return hashlib.sha256(f"mizan:{visitor}".encode()).hexdigest()[:16]  # no address is stored


def full_analyses_today(visitor):
    import datetime
    try:
        data = json.loads(VISITS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    return data.get(datetime.date.today().isoformat(), {}).get(_visitor_key(visitor), 0)


def count_full_analysis(visitor):
    """One more full analysis for this visitor today (only today's counts are kept)."""
    import datetime
    today = datetime.date.today().isoformat()
    try:
        data = json.loads(VISITS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    day = {today: data.get(today, {})}
    day[today][_visitor_key(visitor)] = day[today].get(_visitor_key(visitor), 0) + 1
    try:
        VISITS_FILE.parent.mkdir(exist_ok=True)
        VISITS_FILE.write_text(json.dumps(day), encoding="utf-8")
    except OSError:
        pass


def record_usage(turn, kind, model, usage, effort):
    """Price one call's usage, keep it on the turn, and append it to out/usage.jsonl."""
    counts = {k: getattr(usage, k, 0) or 0 for k in
              ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")}
    rates = PRICES.get(model)
    cost = sum(n * r for n, r in zip(counts.values(), rates)) / 1e6 if rates else 0.0
    entry = {"kind": kind, "model": model, "effort": effort, **counts, "cost_usd": round(cost, 6),
             "priced": bool(rates)}
    turn.usage.append(entry)
    try:
        import datetime
        with open(USAGE_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": datetime.datetime.now().isoformat(timespec="seconds"), **entry}) + "\n")
    except OSError:
        pass  # logging must never break an answer


@dataclass
class Conversation:
    messages: list = field(default_factory=list)  # API history, append-only (keeps the prompt cache valid)
    refs: dict = field(default_factory=dict)      # case id -> number shown to the user, stable for the chat
    sent: set = field(default_factory=set)        # case ids whose text Claude already has
    questions: list = field(default_factory=list)

    def ref(self, case_id):
        return self.refs.setdefault(case_id, len(self.refs) + 1)


QUERY_PROMPT = """حوّل سؤال المستخدم، وقد يكون بالعامية، إلى عبارات بحث قصيرة بالألفاظ القانونية والفقهية التي تُكتب بها الأحكام القضائية السعودية وعناوينها، مثل: «فسخ بيع سيارة معيبة»، «رد ثمن عقار بيع من غير مالكه»، «المطالبة بقيمة فواتير توريد بضاعة»، «رد قرض والدفع بكونه رأس مال مضاربة». إذا كان السؤال متابعةً لسؤال سابق فاجعل العبارات عن الموضوع المقصود. أعد من عبارتين إلى أربع عبارات.
وحدّد كذلك مجال القضية (area) لاقتراح محامٍ متخصص: {areas}.
واذكر المدينة (city) إن ذكرها المستخدم، وإلا فاتركها فارغة."""
QUERY_PROMPT = QUERY_PROMPT.replace("{areas}", "، ".join(f"{k} = {v[0]}" for k, v in AREAS.items()))

QUERY_SCHEMA = {
    "type": "object",
    "properties": {
        "queries": {"type": "array", "items": {"type": "string"}},
        "area": {"type": "string", "enum": list(AREAS)},
        "city": {"type": "string"},
    },
    "required": ["queries", "area", "city"],
    "additionalProperties": False,
}


def legal_queries(client, conv, turn):
    """Ask Claude for search phrases in the courts' own wording; [] if that fails."""
    context = f"السؤال السابق: {conv.questions[-1]}\n" if conv.questions else ""
    params = dict(
        model=QUERY_MODEL,
        max_tokens=4000,
        system=QUERY_PROMPT,
        messages=[{"role": "user", "content": f"{context}السؤال: {turn.question}"}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": QUERY_SCHEMA}},
    )
    if QUERY_MODEL in FALLBACK_MODELS:
        params.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    try:
        response = client.beta.messages.create(**params)
        record_usage(turn, "query", response.model or QUERY_MODEL, response.usage, "low")
        if response.stop_reason != "end_turn":
            return []
        data = json.loads(next(b.text for b in response.content if b.type == "text"))
        turn.area = data.get("area") if data.get("area") in AREAS else ""
        turn.city = (data.get("city") or "").strip()
        return [q.strip() for q in data["queries"] if q.strip()][:4]
    except Exception:  # the search still runs on the user's own words
        return []


def guess_area(turn):
    """Practice area from keywords and the categories of the closest judgments (no Claude)."""
    words = set()
    for w in re.findall(r"\w+", normalize(turn.question)):
        words.add(w)
        for p in ("وال", "بال", "فال", "لل", "ال", "و", "ب", "ف", "ل"):  # بالشركه، والراتب، لزوجي
            if w.startswith(p) and len(w) - len(p) >= 3:
                w = w[len(p):]
                words.add(w)
                break
        for s in ("ني", "ها", "هم", "تي", "ات", "ين", "ون", "ي", "ه"):  # يهددني، سيارتي، راتبه
            if w.endswith(s) and len(w) - len(s) >= 3:
                words.add(w[: -len(s)])
                words.add(w[: -len(s)] + "ه")  # سيارتي -> سيار -> سياره
    scores = {k: sum(w in words for w in kw.split()) for k, (_, kw) in AREAS.items()}
    for _, case, _ in turn.hits[:3]:
        area = case_area(case)
        if area in scores:
            scores[area] += 1
    best = max(scores, key=scores.get)
    return best if scores[best] else ""


# ---------------------------------------------------------------------------
# Lawyers of the platform
# ---------------------------------------------------------------------------

def load_lawyers(allow_example=False):
    """(lawyers, is_example): data/lawyers.json, or the example file when allowed (admin mode)."""
    for path, example in ((LAWYERS_FILE, False), (LAWYERS_EXAMPLE, True)):
        if path.exists() and (not example or allow_example):
            data = json.loads(path.read_text(encoding="utf-8"))
            return [x for x in data.get("lawyers", []) if x.get("available", True)], example
    return [], False


def suggest_lawyers(lawyers, area, city="", n=3):
    """Lawyers who practise in the case's area, those in the user's city first, then by rating
    and experience. Lawyers marked "general" are offered when nobody covers the area."""
    if not lawyers:
        return []
    city = normalize(city)

    def rank(x):
        in_city = bool(city) and any(normalize(c) in city or city in normalize(c) for c in x.get("cities", []))
        return (not in_city, -(x.get("rating") or 0), -(x.get("years_experience") or 0))

    matched = [x for x in lawyers if area and area in x.get("specialties", [])]
    if not matched:
        matched = [x for x in lawyers if "general" in x.get("specialties", [])]
    return sorted(matched, key=rank)[:n]


# ---------------------------------------------------------------------------
# Intake: up to seven questions to understand the case before any advice
# ---------------------------------------------------------------------------

INTAKE_EFFORT = "medium"  # the questions decide what the advice can rest on
FOLLOW_UP_EFFORT = "low"  # the later "is it clear now?" checks: a smaller judgment on known facts
MAX_INTAKE_QUESTIONS = 7
# Claude-written questions get at most one follow-up round when the case is still unclear. Question-bank
# topics get none: their questions already cover the facts the articles turn on, and the advice states
# what changes with each unanswered one (a paid check ran in 4 of 5 live tests and mostly re-asked them).
MAX_INTAKE_ROUNDS = 2

FOLLOW_UP_NOTE = """<round>هذه جولة متابعة رقم {round}: لديك وصف المستخدم وإجاباته عن الأسئلة السابقة.
إذا كانت الوقائع تكفي الآن لتوجيهه توجيهاً صحيحاً فاجعل needs_details = false ولا تطرح أسئلة.
وإلا فاطرح فقط الأسئلة الضرورية التي ما زالت تنقص (عادةً من سؤال إلى ثلاثة)، ولا تكرر أي سؤال سبق طرحه، سواء أجاب عنه أم تركه.</round>
"""

INTAKE_PROMPT = """أنت «ميزان»، مساعد قانوني للجمهور في المملكة العربية السعودية. وصف لك شخص مشكلته، وقبل أن تقدّم له أي رأي أو نصيحة تحتاج إلى فهم قضيته.
اطرح عليه حتى سبعة أسئلة (questions)، مرتبة من الأهم، قصيرة وبلغة بسيطة يفهمها غير المتخصص:
- اسأل عن الوقائع التي يتوقف عليها الحكم في مسألته؛ استعن بالمواد النظامية والأحكام المرفقة لتعرفها (مثل: هل كان المشتري يعلم بالعيب عند الشراء؟ هل استعمل المبيع بعد علمه بالعيب؟).
- وغطِّ ما يلزم من: الطرف الآخر وصفته (فرد، شركة، صاحب عمل، جهة حكومية، قريب)، والتواريخ والمدد، ووجود عقد أو مستندات أو رسائل أو شهود، والمبالغ، وما فعله حتى الآن (تواصل، شكوى، تراضي، دعوى في ناجز، حكم صادر)، وما يريده تحديداً.
- لا تسأل عن شيء ذكره في وصفه، ولا عن مدينته (تُطلب منه في خانة مستقلة)، ولا تطلب رقم هوية ولا أسماء كاملة ولا بيانات حسابات.
- لا تسأل سؤالاً لا تتغير النصيحة بجوابه. واكتب مع كل سؤال سببه (why) في جملة قصيرة يقرؤها المستخدم: ما الذي يتغير في حقه أو في الخطوة التالية بحسب جوابه، مع رقم المادة إن كانت في المراجع المرفقة.
- إذا كانت للسؤال إجابات محددة فضعها في options (مثل: نعم، لا)، وإلا فاترك options فارغة.
إذا كان سؤاله عاماً لا يخص قضية بعينها (مثل نص مادة أو معنى مصطلح) أو كان وصفه كافياً، فاجعل needs_details = false ولا تطرح أسئلة.

واكتب كذلك من عبارتين إلى أربع عبارات بحث قصيرة (queries) بالألفاظ القانونية والفقهية التي تُكتب بها الأحكام السعودية وعناوينها، مثل: «فسخ بيع سيارة معيبة»، «المطالبة بقيمة فواتير توريد بضاعة».
وحدّد مجال القضية (area): {areas}.
واذكر المدينة (city) إن ذكرها، وإلا فاتركها فارغة."""
INTAKE_PROMPT = INTAKE_PROMPT.replace("{areas}", "، ".join(f"{k} = {v[0]}" for k, v in AREAS.items()))

INTAKE_SCHEMA = {
    "type": "object",
    "properties": {
        "needs_details": {"type": "boolean"},
        "questions": {"type": "array", "items": {
            "type": "object",
            "properties": {"question": {"type": "string"}, "why": {"type": "string"},
                           "options": {"type": "array", "items": {"type": "string"}}},
            "required": ["question", "why", "options"],
            "additionalProperties": False,
        }},
        "queries": {"type": "array", "items": {"type": "string"}},
        "area": {"type": "string", "enum": list(AREAS)},
        "city": {"type": "string"},
    },
    "required": ["needs_details", "questions", "queries", "area", "city"],
    "additionalProperties": False,
}

# The usual intake questions, used when Claude cannot write case-specific ones.
STANDARD_QUESTIONS = [
    {"question": "من الطرف الآخر في المشكلة؟",
     "why": "يحدد الجهة المختصة: المحكمة العامة أو التجارية أو العمالية أو الأحوال الشخصية أو ديوان المظالم.",
     "options": ["فرد", "شركة أو مؤسسة", "صاحب العمل", "جهة حكومية", "أحد الأقارب"]},
    {"question": "متى بدأت المشكلة؟ وهل هناك موعد قريب (استحقاق، جلسة، مهلة)؟",
     "why": "لكثير من الدعاوى مدد لا تُسمع بعدها، فالتاريخ يحدد ما يلزمك فعله الآن.", "options": []},
    {"question": "هل لديك عقد أو مستندات أو رسائل أو شهود تثبت ما تقول؟",
     "why": "قوة موقفك تتوقف على ما تستطيع إثباته، والرسائل الإلكترونية لها حكم الكتابة.",
     "options": ["نعم", "بعضها", "لا"]},
    {"question": "هل في المسألة مبلغ مالي؟ وكم هو تقريباً؟",
     "why": "يحدد المحكمة المختصة أحياناً، وما زاد على 100 ألف ريال لا يثبت بشهادة الشهود.", "options": []},
    {"question": "ماذا فعلت حتى الآن؟",
     "why": "يحدد الخطوة التالية: محاولة ودية، أو شكوى، أو دعوى، أو تنفيذ حكم صادر.",
     "options": ["لا شيء بعد", "تواصلت مع الطرف الآخر", "قدّمت شكوى", "تقدّمت عبر تراضي", "رفعت دعوى في ناجز", "صدر حكم"]},
    {"question": "ماذا تريد أن تحقق تحديداً؟",
     "why": "لكل طلب دعواه وشروطه، فالنصيحة تبدأ مما تريده.", "options": []},
]

CITIES = ("الرياض", "جدة", "مكة المكرمة", "المدينة المنورة", "الدمام", "الخبر", "الظهران", "الأحساء", "القطيف",
          "الجبيل", "الطائف", "تبوك", "بريدة", "عنيزة", "حائل", "أبها", "خميس مشيط", "جازان", "نجران", "ينبع",
          "الباحة", "عرعر", "سكاكا", "القريات", "حفر الباطن", "المجمعة", "الخرج")


def find_city(text):
    t = normalize(text)
    return next((c for c in CITIES if normalize(c) in t), "")


@dataclass
class Intake:
    """What the first look at a case produced: questions for the user, and search hints."""
    question: str
    needs_details: bool
    questions: list  # [{"question", "options"}]
    queries: list = field(default_factory=list)
    area: str = ""
    city: str = ""
    usage: list = field(default_factory=list)
    standard: bool = False  # True when these are the standard questions, not case-specific ones
    round: int = 1          # 1 = the first questions; 2+ = follow-ups after earlier answers
    topic: str = ""         # question-bank topic name when the questions came from data/intake_topics.json
    categories: list = field(default_factory=list)  # that topic's judgment categories ([] = none in the library)
    known: list = field(default_factory=list)   # [{"question", "why", "answer"}]: answered by the description
    pinned: list = field(default_factory=list)  # the topic's articles, attached to the advice


def normalize_map(text):
    """normalize(text) and, for each of its characters, the index of the character it came from,
    so a match in the normalized text can be quoted in the user's own spelling."""
    out, where = [], []
    for i, ch in enumerate(text):
        for c in normalize(ch):
            out.append(c)
            where.append(i)
    return "".join(out), where


def known_answer(q, text, norm=None, where=None):
    """The answer the description already gives to question q (via its `known` patterns), or ""."""
    if norm is None:
        norm, where = normalize_map(text)
    for pattern, answer in q.get("_known", []):
        m = pattern.search(norm)
        if m and m.end() > m.start():
            if answer == "$0":
                return text[where[m.start()]:where[m.end() - 1] + 1].strip(" ،,.")
            return answer
    return ""


def bank_intake(library, question, no_claude=False):
    """Questions from the question bank, with no Claude call, when one topic clearly fits the
    description; None otherwise (then intake() asks Claude). Questions the description already
    answers are not asked: they go to `known` with the answer taken from it. With no_claude (no
    API key), a lower score is accepted as long as the topic is clearly ahead of the next."""
    ranked = library.match_topic(question)
    if not ranked:
        return None
    (topic, score), second = ranked[0], (ranked[1][1] if len(ranked) > 1 else 0.0)
    if score < (TOPIC_MIN_NO_CLAUDE if no_claude else TOPIC_MIN) or score - second < TOPIC_MARGIN:
        return None
    norm, where = normalize_map(question)
    known, ask = [], []
    for q in topic["questions"]:
        answer = known_answer(q, question, norm, where)
        if answer:
            known.append({"question": q["question"], "why": q.get("why", ""), "answer": answer,
                          "_articles": q.get("_articles", [])})
        else:
            ask.append(q)
    return Intake(question, bool(ask), ask[:MAX_INTAKE_QUESTIONS], list(topic.get("queries", [])),
                  topic.get("area", ""), find_city(question), topic=topic["name"],
                  categories=list(topic.get("categories", [])), known=known, pinned=list(topic["_articles"]))


ARTICLE_LOOKUP = re.compile(r"\b(?:نص|تنص|ينص|تقول|اعرض|اكتب لي|اقرأ)\b")


def direct_article_answer(library, question):
    """'ما نص المادة 65 من نظام الإثبات؟' answered from the law library, with no Claude call.
    Only short requests for an article's text; asking how it applies goes to Claude."""
    if len(question) > 90 or not ARTICLE_LOOKUP.search(question):
        return None
    articles = library.cited_articles(question)
    if not articles:
        return None
    parts = []
    for a in articles[:3]:
        status = a["status"] + (f"، عُدّلت بـ{a['amended_by']}" if a.get("amended_by") else "")
        parts.append(f"**المادة {a['number']} من {a['law']}** ({status} · النظام {a['law_status']})\n\n"
                     f"{a['text']}\n\n[النص على البوابة القانونية لوزارة العدل]({a['url']})")
    parts.append("إذا أردت أن تعرف كيف تنطبق على حالتك، فاكتب تفاصيل مشكلتك.")
    return "\n\n".join(parts)


def intake(client, library, conv, question, round=1):
    """Up to seven questions about the facts the case turns on, written from the description and the
    closest articles and judgment summaries. Falls back to STANDARD_QUESTIONS if the first call fails.

    For round > 1, `question` is the case so far (case_with_answers); Claude asks only what is
    still missing, or nothing when the facts suffice."""
    articles = library.search_articles(question, k=6)
    cases = library.search(question, k=3)
    context = "\n".join(f"<article law=\"{a['law']}\" number=\"{a['number']}\">{a['text']}</article>" for a, _ in articles)
    context += "\n" + "\n".join(f"<judgment title=\"{c['title']}\">{c['summary']}</judgment>" for c, _ in cases)
    prior = f"<earlier_question>{conv.questions[-1]}</earlier_question>\n" if conv.questions else ""
    note = FOLLOW_UP_NOTE.replace("{round}", str(round)) if round > 1 else ""
    effort = INTAKE_EFFORT if round == 1 else FOLLOW_UP_EFFORT
    params = dict(
        model=MODEL,
        max_tokens=8000,
        system=cached_system(INTAKE_PROMPT),
        messages=[{"role": "user", "content": f"{note}{prior}<description>\n{question}\n</description>\n"
                                              f"<reference>\n{context}\n</reference>"}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": INTAKE_SCHEMA}},
    )
    if MODEL in FALLBACK_MODELS:
        params.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    if round > 1:  # a failed follow-up check just means: advise with what we have
        result = Intake(question, False, [], city=find_city(question), round=round)
    else:
        result = Intake(question, True, STANDARD_QUESTIONS, city=find_city(question), standard=True)
    try:
        response = client.beta.messages.create(**params)
        holder = Turn(question, [])
        record_usage(holder, "intake" if round == 1 else "follow-up check", response.model or MODEL,
                     response.usage, effort)
        result.usage = holder.usage
        if response.stop_reason != "end_turn":
            return result
        data = json.loads(next(b.text for b in response.content if b.type == "text"))
    except Exception:
        return result
    questions = [{"question": q["question"].strip(), "why": (q.get("why") or "").strip(),
                  "options": [o.strip() for o in q.get("options", []) if o.strip()]}
                 for q in data.get("questions", []) if q.get("question", "").strip()][:MAX_INTAKE_QUESTIONS]
    return Intake(question, bool(data.get("needs_details")) and bool(questions), questions,
                  [q.strip() for q in data.get("queries", []) if q.strip()][:4],
                  data.get("area") if data.get("area") in AREAS else "",
                  (data.get("city") or "").strip() or find_city(question), result.usage, round=round)


def answered_anything(answers, extra=""):
    return any(a.strip() for a in answers.values()) or bool(extra.strip())


def case_facts(info, answers=None):
    """[{question, answer, why, articles, source}]: each fact the case turns on, from the description
    ("وصفك"), the answers ("إجابتك") or still unknown (answer ""), with the articles it rests on."""
    if not info:
        return []
    answers = answers or {}
    facts = [{"question": k["question"], "answer": k["answer"], "why": k.get("why", ""),
              "articles": k.get("_articles", []), "source": "وصفك"} for k in info.known]
    for i, q in enumerate(info.questions):
        a = (answers.get(i) or "").strip()
        facts.append({"question": q["question"], "answer": a, "why": q.get("why", ""),
                      "articles": q.get("_articles", []), "source": "إجابتك" if a else ""})
    return facts


def case_with_answers(info, answers, extra="", city=""):
    """The description plus the case's facts, as one text for search and for the advice: each answer
    with the reason its question was asked (the article it turns on), so the advice can build on it.
    From round 2 on, info.question is already the case so far, and this round's answers are added."""
    def why(q):
        return f"\n  (سبب السؤال: {q['why']})" if q.get("why") else ""

    answered = [(q, answers.get(i, "").strip()) for i, q in enumerate(info.questions)]
    lines = [info.question if info.round > 1 else f"وصف المستخدم لمشكلته:\n{info.question}"]
    facts = [f"- {k['question']} ← {k['answer']} [من وصفه]{why(k)}" for k in info.known]
    facts += [f"- {q['question']} ← {a}{why(q)}" for q, a in answered if a]
    if facts:
        label = "وقائع القضية من أسئلة ميزان" if info.round == 1 else f"إجاباته عن أسئلة المتابعة ({info.round})"
        lines.append(f"{label}:\n" + "\n".join(facts))
    skipped = [f"- {q['question']}{why(q)}" for q, a in answered if not a]
    if skipped:
        lines.append("أسئلة لم يُجب عنها (مجهولة؛ بيّن أثرها إن كانت تغيّر النتيجة):\n" + "\n".join(skipped))
    if extra.strip():
        lines.append(f"أضاف: {extra.strip()}")
    if city.strip():
        lines.append(f"مدينته: {city.strip()}")
    return "\n\n".join(lines)


_WHY_LINE = re.compile(r"\n  \(سبب السؤال: [^\n]*\)")
_UNANSWERED = re.compile(r"\n\nأسئلة لم يُجب عنها[^\n]*(?:\n- [^\n]*)*")


def search_text(case_text):
    """What the person said (description, answers, additions), without the questions' reasons and
    the unanswered questions: those are Mizan's words, and they would pull search toward them."""
    return _UNANSWERED.sub("", _WHY_LINE.sub("", case_text))


def retrieve(library, conv, question, k=5, sources=None, client=None, info=None):
    """Search with the question (plus the previous one, so follow-ups keep their subject) and
    with legal rephrasings, merged by reciprocal rank. The rephrasings come from the intake
    (`info`) when there was one, otherwise from a short Claude call when a client is given."""
    turn = Turn(question, [])
    if info and info.queries:
        turn.queries, turn.area, turn.city, turn.usage = info.queries, info.area, info.city, list(info.usage)
    else:
        turn.queries = legal_queries(client, conv, turn) if client else []
        if info:
            turn.usage = list(info.usage) + turn.usage
    if info:
        turn.topic, turn.categories, turn.pinned = info.topic, list(info.categories), list(info.pinned)
    turn.city = turn.city or find_city(question)
    words = search_text(question)
    queries = [" ".join([words, words] + [search_text(q) for q in conv.questions[-1:]]), *turn.queries]
    fused = {}
    for q in queries:
        for rank, (case, score) in enumerate(library.search(q, k=3 * k, sources=sources)):
            entry = fused.setdefault(case["id"], [case, 0.0, 0.0])
            entry[1] += 1 / (10 + rank)
            entry[2] = max(entry[2], score)
    ranked = sorted(fused.values(), key=lambda e: -e[1])
    turn.hits = [(0, c, s) for c, _, s in ranked[:k]]  # provisional, for guessing the area
    turn.area = turn.area or guess_area(turn)

    # Only judgments that fit the case: the topic's categories when the question bank matched
    # (none when the library has no judgments on that topic), otherwise the case's area.
    if turn.topic:
        keep = [e for e in ranked if e[0]["category"] in turn.categories]
    elif turn.area in AREA_CASES:
        keep = [e for e in ranked if case_area(e[0]) in AREA_CASES[turn.area]]
    else:
        keep = ranked
    if keep:
        floor = JUDGMENT_FLOOR * max(e[2] for e in keep)
        keep = [e for e in keep if e[2] >= floor or (turn.topic and e[0]["category"] in turn.categories)]
    turn.hits = [(conv.ref(c["id"]), c, s) for c, _, s in keep[:k]]
    turn.articles = relevant_articles(library, conv, turn, queries)

    main = AREA_MAIN_LAW.get(turn.area)
    if main and not any(law.startswith(main) for law in library.laws):
        turn.gaps.append(f"نصوص {main} غير متاحة في مكتبة ميزان بعد.")
    elif main and main in library.repealed:  # mostly replaced: its old article numbers must not be cited
        turn.gaps.append(f"{library.repealed[main]}؛ فلا يُستند إلى مواده الملغاة.")
    if not turn.hits and turn.area:
        turn.gaps.append("لا توجد في مكتبة ميزان أحكام قضائية في هذا المجال بعد.")
    return turn


# Procedure that applies to every case of an area, whatever its subject: before a commercial claim the
# defendant must be notified in writing at least 15 days ahead (CC 19, required in nearly all claims by
# CCR 69), and commercial claims are not heard after five years (CC 24).
AREA_PROCEDURE = {
    "commercial": [("نظام المحاكم التجارية", 19), ("اللائحة التنفيذية لنظام المحاكم التجارية", 69),
                   ("نظام المحاكم التجارية", 24)],
}
AREA_PROCEDURE["companies"] = AREA_PROCEDURE["commercial"]


def relevant_articles(library, conv, turn, queries):
    """The articles for the case (see _case_articles), then the procedure of its area (AREA_PROCEDURE)."""
    found = _case_articles(library, conv, turn, queries)
    have = {a["id"] for a, _ in found}
    for key in AREA_PROCEDURE.get(turn.area, []):
        a = library.article_at.get(key)
        if a and a["id"] not in have:
            found.append((a, "procedure"))
            have.add(a["id"])
    return found


def _case_articles(library, conv, turn, queries):
    """Articles the question names; then those the closest (relevant) judgments cite; then search
    matches from the laws that fit the case's area, kept only when at least ARTICLE_FLOOR as close as
    the best match over all the search phrases. At most MAX_ARTICLES."""
    if not library.articles:
        return []
    chosen = [(a, "bank") for a in turn.pinned]  # the articles the topic's questions turn on, in their order
    chosen += [(a, "question") for a in library.cited_articles(search_text(turn.question))]
    if turn.pinned:
        # A question-bank topic brings its own articles: search extras were mostly noise there (a lease
        # article on a car sale), and 1435 judgments cite the old procedure law's numbering.
        return _first_of_each(chosen)[:len(turn.pinned) + 2]
    for _, case, _ in turn.hits[:2]:  # their articles explain their reasoning
        chosen += [(a, "judgment") for a in library.cited_articles(case["text"])[:2]]
    # Anchor on the user's own words: an article must match what they wrote (at least RAW_ANCHOR as
    # well as the best match does); the legal rephrasings only help rank it. Otherwise a topic's
    # generic phrase ("دعوى الخلع") can crowd out what the person actually asked about (custody).
    raw = dict((a["id"], s) for a, s in library.search_articles(queries[0], k=40, floor_ratio=0, area=turn.area))
    helped = {}
    for q in queries[1:]:
        for a, s in library.search_articles(q, k=10, floor_ratio=0, area=turn.area):
            helped[a["id"]] = max(helped.get(a["id"], 0.0), s)
    top_raw = max(raw.values(), default=0.0)
    combined = {i: raw[i] + 0.5 * helped.get(i, 0.0) for i in raw if raw[i] >= max(MIN_SCORE, RAW_ANCHOR * top_raw)}
    if combined:
        floor = max(ARTICLE_MIN, ARTICLE_FLOOR * max(combined.values()))
        chosen += [(library.article_by_id[i], "search")
                   for i, s in sorted(combined.items(), key=lambda kv: -kv[1]) if s >= floor]
    return _first_of_each(chosen)[:MAX_ARTICLES]


def _first_of_each(chosen):
    """[(article, why)] without repeats, keeping each article's first reason."""
    seen, out = set(), []
    for a, why in chosen:
        if a["id"] not in seen:
            seen.add(a["id"])
            out.append((a, why))
    return out


def render_article(a):
    status = a["status"] + (f"، عُدلت بـ{a['amended_by']} في {a['amended_on']}" if a.get("amended_by") else "")
    return (f'<article law="{a["law"]}" number="{a["number"]}" label="{a["article"]}" status="{status}" '
            f'law_status="{a["law_status"]}" path="{a["path"]}">\n{a["text"]}\n</article>')


def user_content(conv, turn):
    """The judgments found for this question, then the question itself.

    Returns (content blocks, ids of the judgments sent in full this time)."""
    blocks, sent, budget = [], set(), MAX_CONTEXT_CHARS
    for rank, (ref, case, _) in enumerate(turn.hits):
        if case["id"] in conv.sent:
            blocks.append(f'<judgment ref="{ref}">أُرفق نصه في رسالة سابقة: {case["title"]}</judgment>')
            continue
        if FULL_TEXTS is not None and rank >= FULL_TEXTS:
            tier = "summary"
        else:
            tier = "full" if len(case["text"]) <= budget else "excerpt"
            if tier == "full" and TOP_JUDGMENT == "core":
                tier = "core"
        block = render_case(case, ref, tier=tier)
        budget -= len(block)
        blocks.append(block)
        if tier in ("full", "core"):
            sent.add(case["id"])
    found = "\n\n".join(blocks) if blocks else "لم يعثر البحث على أحكام قريبة من هذا السؤال في المكتبة."
    content = [{"type": "text", "text": f"<retrieved_judgments>\n{found}\n</retrieved_judgments>"}]
    if turn.articles:
        parts = []
        for a, _ in turn.articles:
            if a["id"] in conv.sent:
                parts.append(f'<article law="{a["law"]}" number="{a["number"]}">أُرفق نصها في رسالة سابقة</article>')
            else:
                parts.append(render_article(a))
                sent.add(a["id"])
        retrieved = max(a.get("retrieved", "") for a, _ in turn.articles)
        content.append({"type": "text", "text": f'<law_articles source="البوابة القانونية لوزارة العدل" '
                                                f'retrieved="{retrieved}">\n' + "\n".join(parts) + "\n</law_articles>"})
    limits = deadlines(turn)
    if limits:  # every time limit in the attached articles, so none is left out of the steps
        content.append({"type": "text", "text": "<deadlines>\n" + "\n".join(
            f"- المادة {a['number']} من {a['law']}: {clause}" for a, clause in limits) + "\n</deadlines>"})
    if turn.gaps:  # tell Claude what the library lacks, so the answer says it rather than guessing
        content.append({"type": "text", "text": "<library_note>\n" + "\n".join(turn.gaps) + "\n</library_note>"})
    content.append({"type": "text", "text": f"<question>\n{turn.question}\n</question>"})
    return content, sent


class AssistantError(Exception):
    """A failure to show the user, already worded in Arabic."""


def stream_answer(client, conv, turn):
    """Yield the answer's text as it arrives; the exchange is added to conv when it completes."""
    import anthropic

    content, sent = user_content(conv, turn)
    messages = conv.messages + [{"role": "user", "content": content}]
    # Two cache points: the system prompt (the same for every user, so one person's question makes it
    # cheap for whoever asks within 5 minutes) and, automatically, the end of the conversation (for follow-ups).
    # The answer is the consultation paper's fields (REPORT_SCHEMA), streamed as JSON: parse_partial_json()
    # reads it while it arrives, and report_view.paper() lays it out.
    params = dict(model=MODEL, max_tokens=64000, system=cached_system(SYSTEM_PROMPT), messages=messages,
                  thinking={"type": "adaptive"},
                  output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": REPORT_SCHEMA}},
                  cache_control={"type": "ephemeral"})
    if MODEL in FALLBACK_MODELS:  # a safety-classifier decline is retried on a fallback model
        params.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    try:
        with client.beta.messages.stream(**params) as stream:
            for text in stream.text_stream:
                yield text
            final = stream.get_final_message()
        record_usage(turn, "answer", final.model or MODEL, final.usage, EFFORT)
    except anthropic.AuthenticationError:
        raise AssistantError("مفتاح Anthropic غير صالح أو غير موجود. اضبط المتغير ANTHROPIC_API_KEY ثم أعد التشغيل.")
    except anthropic.PermissionDeniedError:
        raise AssistantError("المفتاح لا يملك صلاحية استخدام هذا النموذج.")
    except anthropic.RateLimitError:
        raise AssistantError("تجاوزت حد الطلبات المسموح مؤقتاً. انتظر قليلاً ثم أعد المحاولة.")
    except anthropic.APIStatusError as e:
        raise AssistantError(f"تعذّر الحصول على إجابة (خطأ {e.status_code}). أعد المحاولة بعد قليل.")
    except anthropic.APIConnectionError:
        raise AssistantError("تعذّر الاتصال بخدمة Anthropic. تحقق من اتصال الإنترنت.")

    turn.stop_reason = final.stop_reason  # "refusal" / "max_tokens": the app says so under the paper
    if final.stop_reason == "refusal":  # a refused turn must not stay in the thread
        return
    conv.messages = messages + [{"role": "assistant", "content": final.content}]
    conv.sent |= sent
    conv.questions.append(turn.question)


STOP_NOTES = {"refusal": "تعذّر إكمال الإجابة عن هذا الطلب. جرّب صياغة السؤال بطريقة أخرى.",
              "max_tokens": "انقطعت الورقة لطولها. اطلب تكملتها في سؤال متابعة."}


def make_client():
    import anthropic

    key = file_key()
    return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()


def cost_line(turn):
    """One line in Arabic: the question's estimated cost and where its tokens went."""
    if not turn.usage:
        return ""
    fresh = turn.tokens("input_tokens") + turn.tokens("cache_creation_input_tokens")
    cached = turn.tokens("cache_read_input_tokens")
    unpriced = "" if all(u["priced"] for u in turn.usage) else " (نموذج بلا سعر مسجل، لم يُحتسب)"
    return (f"التكلفة التقديرية: ${turn.cost:.4f}{unpriced} · إدخال جديد {fresh:,} رمزاً"
            f" · من الذاكرة المؤقتة {cached:,} · إخراج {turn.tokens('output_tokens'):,}")


# ---------------------------------------------------------------------------
# Terminal use
# ---------------------------------------------------------------------------

WHY = {"bank": "يتوقف عليها سؤال من أسئلة ميزان", "procedure": "إجراء يلزم في مجال القضية",
       "learned": "استند إليها التحليل الكامل في قضايا مشابهة", "question": "ذكرها السؤال",
       "judgment": "استند إليها حكم مسترجع", "search": "بحث"}


def print_hits(turn):
    if not turn.hits:
        print("لا توجد أحكام قريبة من السؤال في المكتبة.")
    for ref, case, score in turn.hits:
        print(f"[{ref}] {case['title']}  ({case['category']}، {case['date_hijri']})  تشابه {score:.2f}")
        print(f"     {case['citation']}")
    if turn.articles:
        print("المواد النظامية:")
    for a, why in turn.articles:
        print(f"  المادة {a['number']} من {a['law']} ({WHY[why]}): {a['text'][:90]}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="ميزان: مساعد قانوني مستند إلى أحكام وزارة العدل")
    parser.add_argument("question", nargs="+", help="السؤال أو وصف القضية")
    parser.add_argument("--search", action="store_true", help="اعرض الأحكام المشابهة فقط، دون Claude")
    parser.add_argument("-k", type=int, default=5, help="عدد الأحكام المسترجعة (الافتراضي 5)")
    parser.add_argument("--direct", action="store_true", help="أجب مباشرة دون الأسئلة التمهيدية")
    args = parser.parse_args()

    library, conv = Library(), Conversation()
    client = make_client() if has_credentials() and not args.search else None
    question, info = " ".join(args.question), None
    direct = direct_article_answer(library, question)
    if direct:
        print(direct)
        return
    if client and not args.direct and sys.stdin.isatty():
        info = bank_intake(library, question) or intake(client, library, conv, question)
        for k in info.known:
            print(f"فهمت من وصفك: {k['question']} {k['answer']}")
        if not info.needs_details and info.known:
            question = case_with_answers(info, {})
        while info.needs_details:
            print("قبل أن أجيبك، أحتاج إلى فهم قضيتك أكثر (اضغط Enter لتخطي أي سؤال):" if info.round == 1
                  else "بقيت نقاط أحتاج إلى توضيحها:")
            answers = {}
            for i, q in enumerate(info.questions):
                hint = f" ({' / '.join(q['options'])})" if q.get("options") else ""
                why = f"\n   لماذا أسأل؟ {q['why']}" if q.get("why") else ""
                answers[i] = input(f"{i + 1}. {q['question']}{hint}{why}\n> ")
            question = case_with_answers(info, answers)
            if info.topic or info.round >= MAX_INTAKE_ROUNDS or not answered_anything(answers):
                break
            follow = intake(client, library, conv, question, round=info.round + 1)
            follow.usage = info.usage + follow.usage
            if not follow.queries:
                follow.queries, follow.area, follow.city = info.queries, info.area or follow.area, info.city or follow.city
            follow.topic, follow.categories = info.topic, info.categories  # the case keeps its topic
            info = follow
    turn = retrieve(library, conv, question, k=args.k, client=client, info=info)
    if turn.queries:
        print("عبارات البحث:", " | ".join(turn.queries))
    if turn.area:
        print("المجال:", AREAS[turn.area][0], f"({turn.city})" if turn.city else "")
    print_hits(turn)
    lawyers, _ = load_lawyers()
    for x in suggest_lawyers(lawyers, turn.area, turn.city):
        print(f"محامٍ مقترح: {x['name']} · {'، '.join(x.get('cities', []))} · {x.get('booking_url', '')}")
    if args.search:
        return
    if client is None:
        print("\nلا يوجد مفتاح Anthropic (ANTHROPIC_API_KEY)، لذا عُرضت نتائج البحث فقط.")
        return
    print()
    try:
        print("يكتب ميزان الورقة…", flush=True)
        raw = "".join(stream_answer(client, conv, turn))
        print(report_to_text(parse_partial_json(raw)) or raw)
        if turn.stop_reason in STOP_NOTES:
            print(STOP_NOTES[turn.stop_reason])
        print(f"\n{cost_line(turn)}")
    except AssistantError as e:
        print(f"\n{e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
