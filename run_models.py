"""Прогон моделей по API.

Проба, один запрос на модель:  python run_models.py --limit 1 --repeats 1 --log data/probe.jsonl
Полный прогон:                 python run_models.py
Прерванный прогон можно запустить снова: готовые запуски пропускаются.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from context_builder import DATA, ContextBuilder
from pipeline import StopRun, cost_fields, is_solved, load_env, run_task


def read_jsonl(path):
    if not Path(path).exists():
        return []
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    tariffs = json.loads((DATA / "tariffs.json").read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="+", default=list(tariffs["models"]))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--log", type=Path, default=DATA / "runs.jsonl")
    args = parser.parse_args()
    load_env()
    if not os.environ.get("OPENAI_API_KEY") or not os.environ.get("OPENAI_BASE_URL"):
        sys.exit("Заполните OPENAI_BASE_URL и OPENAI_API_KEY в файле .env")

    builder = ContextBuilder()
    requests = read_jsonl(DATA / "requests.jsonl")[:args.limit]
    allowed = json.loads((DATA / "decisions.json").read_text(encoding="utf-8"))
    done = {(r["model"], r["request_id"], r["repeat"]) for r in read_jsonl(args.log)}
    with args.log.open("a", encoding="utf-8") as log:
        for repeat in range(1, args.repeats + 1):
            for req in requests:
                for model in args.models:
                    if (model, req["id"], repeat) in done:
                        continue
                    try:
                        run = run_task(builder, model, req["text"], req["request_date"])
                    except StopRun as error:
                        sys.exit(f"Прогон остановлен. {error}")
                    row = {"model": model, "request_id": req["id"], "repeat": repeat,
                           "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           **run, **cost_fields(run, tariffs["models"].get(model), tariffs["usd_rub"]),
                           "solved": is_solved(run, allowed[req["id"]])}
                    log.write(json.dumps(row, ensure_ascii=False) + "\n")
                    log.flush()
                    print(repeat, req["id"], model, run["status"], f"{run['seconds']:.1f} с",
                          "решено" if row["solved"] else "не решено")


if __name__ == "__main__":
    main()
