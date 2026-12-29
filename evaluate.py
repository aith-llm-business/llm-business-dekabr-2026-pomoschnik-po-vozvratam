"""Замер сборки контекста на data/requests.jsonl. Запуск: python evaluate.py"""
import json
import sys

from context_builder import DATA, TOP_K, ContextBuilder

FACTS = ("status", "order_id", "item", "return_deadline")


def evaluate(builder, requests, use_order):
    rows = []
    for req in requests:
        result = builder.build(req["text"], req["request_date"], use_order=use_order)
        got = {**result, "item": result["item"]["name"] if result["item"] else None}
        want = req["expected"]
        found = [r["id"] for r in result["rules"]]
        relevant = set(want["rules"])
        hits = relevant & set(found)
        rows.append({
            "id": req["id"],
            "facts": {f: got[f] == want[f] for f in FACTS},
            "found": found,
            "missed": sorted(relevant - hits),
            "recall": len(hits) / len(relevant) if relevant else None,
        })
    return rows


def summary(rows):
    recalls = [r["recall"] for r in rows if r["recall"] is not None]
    unanswerable = [r for r in rows if r["recall"] is None]
    result = {f"{f}: верно": f"{sum(r['facts'][f] for r in rows)}/{len(rows)}" for f in FACTS}
    result[f"Recall@{TOP_K}"] = f"{sum(recalls) / len(recalls):.3f}"
    result["найдены все нужные пункты"] = f"{sum(x == 1 for x in recalls)}/{len(recalls)}"
    result["пустая выдача там, где ответа нет"] = (
        f"{sum(not r['found'] for r in unanswerable)}/{len(unanswerable)}"
    )
    return result


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    lines = (DATA / "requests.jsonl").read_text(encoding="utf-8").splitlines()
    requests = [json.loads(line) for line in lines if line.strip()]
    builder = ContextBuilder()
    for name, use_order in (("Только текст", False), ("Текст и данные заказа", True)):
        rows = evaluate(builder, requests, use_order)
        print(f"\n== {name} ==")
        for key, value in summary(rows).items():
            print(f"{key}: {value}")
        print("Ошибки:")
        for r in rows:
            wrong = [f for f, ok in r["facts"].items() if not ok]
            if wrong or r["missed"]:
                print(f"  {r['id']}: неверно {wrong}, не найдены {r['missed']}, выдача {r['found']}")


if __name__ == "__main__":
    main()
