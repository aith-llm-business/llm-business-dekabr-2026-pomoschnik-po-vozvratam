"""Сборка контекста: текст обращения -> заказ, сроки и пункты регламента.

Запуск: python context_builder.py "текст обращения" [ГГГГ-ММ-ДД]
"""
import json
import math
import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
TOP_K = 5

STOP_WORDS = set(
    "а без бы в вам вас во вот вы где да для до его ее если еще же за и из или им их к как "
    "ко ли мне мой моя мы на над не него нее но ну о об он она они от по под при про с со "
    "так там то тоже только у уже что чтобы это этот эта эти я "
    "здравствуйте добрый день пожалуйста хочу можно".split()
)
ENDINGS = re.compile(
    r"(иями|ями|ами|ого|его|ому|ему|ыми|ими|иях|ях|ах|ией|ий|ый|ой|ей|ая|яя|ое|ее|ые|ие|"
    r"ую|юю|ов|ев|ом|ем|ам|ям|ия|ию|ии|ть|ет|ит|ут|ют|ат|ят|ла|ло|ли|[аеиоуыьэюяй])$"
)
CURRENCY = r"(?!\d|\s*(?:руб|р\b|₽))"
ORDER_AFTER_WORD = re.compile(r"(?:заказ\w*|№)\D{0,12}?(\d{3,6})" + CURRENCY, re.I)
ORDER_LIST = re.compile(r"заказ\w*\D{0,12}?\d{3,6}((?:\s*(?:,|и)\s*№?\s*\d{3,6}" + CURRENCY + ")+)", re.I)


def tokens(text):
    """Слова без служебных слов и с грубо отрезанными окончаниями."""
    result = []
    for word in re.findall(r"[а-яa-z]+", text.lower().replace("ё", "е")):
        if word in STOP_WORDS:
            continue
        stem = ENDINGS.sub("", word)
        result.append(stem if len(stem) >= 3 else word)
    return result


def load_rules(path=DATA / "reglament.md"):
    """Каждый пункт вида «### 1.1 Заголовок» становится отдельным фрагментом."""
    text = Path(path).read_text(encoding="utf-8")
    pattern = r"^### (\d+\.\d+) (.+)\n(.+(?:\n(?!#|\n).+)*)"
    return [
        {"id": m[1], "title": m[2].strip(), "text": m[3].strip()}
        for m in re.finditer(pattern, text, re.M)
    ]


class RuleSearch:
    """Полнотекстовый поиск BM25 по пунктам регламента."""

    def __init__(self, rules, k1=1.5, b=0.75):
        self.rules, self.k1, self.b = rules, k1, b
        self.docs = [Counter(tokens(r["title"] + " " + r["text"])) for r in rules]
        self.sizes = [sum(d.values()) for d in self.docs]
        self.mean_size = sum(self.sizes) / len(self.sizes)
        self.doc_freq = Counter(word for d in self.docs for word in d)

    def search(self, query, limit):
        scored = []
        for rule, doc, size in zip(self.rules, self.docs, self.sizes):
            score = 0.0
            for word in set(tokens(query)):
                if word in doc:
                    df = self.doc_freq[word]
                    idf = math.log(1 + (len(self.docs) - df + 0.5) / (df + 0.5))
                    norm = self.k1 * (1 - self.b + self.b * size / self.mean_size)
                    score += idf * doc[word] * (self.k1 + 1) / (doc[word] + norm)
            if score > 0:
                scored.append((score, rule))
        scored.sort(key=lambda pair: -pair[0])
        return [rule for _, rule in scored[:limit]]


def find_order_ids(text):
    ids = ORDER_AFTER_WORD.findall(text)
    for tail in ORDER_LIST.findall(text):
        ids += re.findall(r"\d{3,6}", tail)
    return list(dict.fromkeys(ids))


def find_item(text, items):
    """Единственный товар заказа или товар, название которого есть в тексте."""
    if len(items) == 1:
        return items[0]
    words = set(tokens(text))
    named = [item for item in items if words & set(tokens(item["name"]))]
    if len(named) > 1:
        # «верну только туфли, а платье оставлю»
        only = re.search(r"только\s+([а-яё]+)", text.lower())
        if only:
            named = [i for i in named if set(tokens(only[1])) & set(tokens(i["name"]))]
    return named[0] if len(named) == 1 else None


def last_day(delivered_at, days):
    """Отсчёт со следующего дня после доставки, последний день включён (пункт 1.4)."""
    if delivered_at is None or days is None:
        return None
    return date.fromisoformat(delivered_at) + timedelta(days=days)


class ContextBuilder:
    def __init__(self, data=DATA):
        data = Path(data)
        self.rules = load_rules(data / "reglament.md")
        self.by_id = {r["id"]: r for r in self.rules}
        orders = json.loads((data / "orders.json").read_text(encoding="utf-8"))
        self.orders = {o["order_id"]: o for o in orders}
        self.periods = json.loads((data / "return_periods.json").read_text(encoding="utf-8"))
        self.index = RuleSearch(self.rules)

    def build(self, text, request_date, use_order=True, top_k=TOP_K):
        """use_order=False оставляет в поиске правил только текст обращения."""
        ids = find_order_ids(text)
        order = self.orders.get(ids[0]) if len(ids) == 1 else None
        item = find_item(text, order["items"]) if order else None
        if not ids:
            status = "order_not_specified"
        elif len(ids) > 1:
            status = "several_orders"
        elif order is None:
            status = "order_not_found"
        elif item is None:
            status = "item_not_specified"
        elif order["delivered_at"] is None:
            status = "not_delivered"
        else:
            status = "ok"

        period = self.periods["categories"][item["category"]] if item else None
        delivered = order["delivered_at"] if order else None
        deadline = last_day(delivered, period["days"]) if period else None
        defect_deadline = last_day(delivered, self.periods["defect"]["days"]) if item else None
        today = date.fromisoformat(request_date)

        first = []
        if use_order and status == "not_delivered":
            first = ["1.6"]
        elif use_order and period:
            first = period["rules"]
        found = [r["id"] for r in self.index.search(text, len(self.rules))]
        rule_ids = list(dict.fromkeys([*first, *found]))[:top_k]

        return {
            "status": status,
            "order_id": ids[0] if len(ids) == 1 else None,
            "order": order,
            "item": item,
            "return_deadline": deadline.isoformat() if deadline else None,
            "return_in_time": today <= deadline if deadline else None,
            "defect_deadline": defect_deadline.isoformat() if defect_deadline else None,
            "rules": [self.by_id[i] for i in rule_ids],
        }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    day = sys.argv[2] if len(sys.argv) > 2 else date.today().isoformat()
    print(json.dumps(ContextBuilder().build(sys.argv[1], day), ensure_ascii=False, indent=2))
