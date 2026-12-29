"""Таблицы, экономика и график по журналу. Запуск: python report.py"""
import argparse
import json
import math
from pathlib import Path

from context_builder import DATA
from run_models import read_jsonl

ROOT = DATA.parent
PLAN = 2000  # обращений в месяц, допущение из README.md


def quantile(values, q):
    """Линейная интерполяция между соседними значениями."""
    values = sorted(values)
    pos = (len(values) - 1) * q
    low, high = math.floor(pos), math.ceil(pos)
    return values[low] + (values[high] - values[low]) * (pos - low)


def total(run, field):
    """Сумма по всем вызовам запуска или None, если хотя бы один вызов не вернул расход."""
    values = [call[field] for call in run["calls"]]
    return None if any(v is None for v in values) else sum(values)


def known(run, field):
    return sum(call[field] or 0 for call in run["calls"])


def run_cost(run, tariff):
    """Доллары. Токены из кэша входят во входные и считаются один раз, по своему тарифу."""
    cached = known(run, "cached_tokens")
    fresh = known(run, "input_tokens") - cached
    return (fresh * tariff["input"] + cached * tariff["cached"]
            + known(run, "output_tokens") * tariff["output"]) / 1e6


def model_stats(runs, tariff, rate, fixed):
    cost = sum(run_cost(r, tariff) for r in runs) * rate
    solved = sum(r["solved"] for r in runs)
    per_task = cost / solved if solved else None
    return {
        "runs": len(runs), "solved": solved, "errors": sum(r["status"] != "ok" for r in runs),
        "missing": sum(total(r, "input_tokens") is None or total(r, "output_tokens") is None for r in runs),
        "cost": cost, "per_task": per_task,
        "month": per_task * PLAN + fixed if solved else None,
    }


def server_stats(runs, server, output_speed):
    """Запросы идут по одному. На решённую задачу приходится и время неудачных попыток."""
    solved = sum(r["solved"] for r in runs)
    busy = sum(known(r, "input_tokens") / server["input_tokens_per_second"]
               + known(r, "output_tokens") / output_speed for r in runs)
    seconds = busy / solved
    hours = 24 * 365 / 12
    fixed = (server["price_rub"] / server["life_months"] + server["hosting_rub_month"]
             + server["maintenance_rub_month"] + server["idle_kw"] * hours * server["electricity_rub_kwh"])
    return {
        "seconds": seconds, "fixed": fixed,
        "variable": seconds / 3600 * server["extra_load_kw"] * server["electricity_rub_kwh"],
        "capacity": int(server["hours_per_month"] * 3600 / server["peak_factor"] / seconds),
    }


def server_cost(tasks, s):
    """За пределом мощности докупается ещё один такой же сервер."""
    return max(1, math.ceil(tasks / s["capacity"])) * s["fixed"] + tasks * s["variable"]


def break_even(api_per_task, s):
    """Наименьшее число задач, при котором сервер не дороже API, или None."""
    saving = api_per_task - s["variable"]
    if saving <= 0:
        return None
    for servers in range(1, 1001):
        tasks = math.ceil(servers * s["fixed"] / saving)
        if tasks <= servers * s["capacity"]:
            return max(tasks, (servers - 1) * s["capacity"] + 1)
    return None


def money(x):
    if x is None:
        return "нельзя оценить"
    return f"{x:,.4f}".replace(",", " ").replace(".", ",") if x < 1 else f"{x:,.2f}".replace(",", " ").replace(".", ",")


def number(x):
    return f"{x:,}".replace(",", " ")


def chart(lines, capacities, points, top):
    """График в SVG. Обе оси логарифмические."""
    w, h, left, bottom, up, right = 1000, 640, 90, 70, 30, 290
    xs = [10 ** (2 + i * (math.log10(top) - 2) / 400) for i in range(401)]
    ys = [f(x) for _, _, f in lines for x in xs]
    y0, y1 = math.floor(math.log10(min(ys))), math.ceil(math.log10(max(ys)))
    px = lambda x: left + (math.log10(x) - 2) / (math.log10(top) - 2) * (w - left - right)
    py = lambda y: h - bottom - (math.log10(y) - y0) / (y1 - y0) * (h - bottom - up)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" font-family="Arial" font-size="13">',
           f'<rect width="{w}" height="{h}" fill="#fff"/>']
    for e in range(2, int(math.log10(top)) + 1):
        svg.append(f'<path d="M{px(10**e):.1f} {up}V{h-bottom}" stroke="#e5e5e5"/><text x="{px(10**e):.1f}" y="{h-bottom+20}" text-anchor="middle">{number(10**e)}</text>')
    for e in range(y0, y1 + 1):
        label = number(10 ** e) if e >= 0 else str(10 ** e).replace(".", ",")
        svg.append(f'<path d="M{left} {py(10**e):.1f}H{w-right}" stroke="#e5e5e5"/><text x="{left-8}" y="{py(10**e)+4:.1f}" text-anchor="end">{label}</text>')
    for x, color, label in [(PLAN, "#555", f"План: {number(PLAN)}")] + capacities:
        if 100 <= x <= top:
            svg.append(f'<path d="M{px(x):.1f} {up}V{h-bottom}" stroke="{color}" stroke-dasharray="5 4"/>')
    for i, (name, color, f) in enumerate(lines):
        path = "L".join(f"{px(x):.1f} {py(f(x)):.1f}" for x in xs)
        svg.append(f'<path d="M{path}" fill="none" stroke="{color}" stroke-width="2.5"/>')
        svg.append(f'<path d="M{w-right+20} {up+15+i*24}h24" stroke="{color}" stroke-width="3"/><text x="{w-right+52}" y="{up+19+i*24}">{name}</text>')
    row = up + 19 + len(lines) * 24 + 16
    for x, color, label in [(PLAN, "#555", f"План: {number(PLAN)}")] + capacities:
        svg.append(f'<path d="M{w-right+20} {row-4}h24" stroke="{color}" stroke-width="2" stroke-dasharray="5 4"/><text x="{w-right+52}" y="{row}">{label}</text>')
        row += 24
    for x, y in points:
        if 100 <= x <= top:
            svg.append(f'<circle cx="{px(x):.1f}" cy="{py(y):.1f}" r="6" fill="#fff" stroke="#111" stroke-width="2"/>')
    if points:
        svg.append(f'<circle cx="{w-right+32}" cy="{row-4}" r="6" fill="#fff" stroke="#111" stroke-width="2"/><text x="{w-right+52}" y="{row}">Сервер сравнялся с API</text>')
    svg.append(f'<text x="{(left+w-right)/2}" y="{h-20}" text-anchor="middle">Решённых задач в месяц (логарифмическая шкала)</text>')
    svg.append(f'<text transform="translate(20 {(h-bottom+up)/2}) rotate(-90)" text-anchor="middle">Расходы за месяц, ₽ (логарифмическая шкала)</text></svg>')
    return "\n".join(svg)


def build(log, out):
    tariffs = json.loads((DATA / "tariffs.json").read_text(encoding="utf-8"))
    server = json.loads((DATA / "server.json").read_text(encoding="utf-8"))
    rate, fixed = tariffs["usd_rub"], tariffs["fixed_rub_per_month"]
    runs = read_jsonl(log)
    by_model = {m: [r for r in runs if r["model"] == m] for m in tariffs["models"]}
    by_model = {m: rs for m, rs in by_model.items() if rs}
    if not by_model:
        raise SystemExit("В журнале нет запусков")
    stats = {m: model_stats(rs, tariffs["models"][m], rate, fixed) for m, rs in by_model.items()}
    md = ["# Результаты прогона", "", f"Создано командой `python report.py` по журналу `{Path(log).name}`.", ""]
    for m, rs in by_model.items():
        md += [f"## {m}", "", f"Запусков: {len(rs)}, с ошибкой: {stats[m]['errors']}, без полных данных о токенах: {stats[m]['missing']}.", "",
               "| Показатель за запуск | p50 | p90 | p95 |", "|---|---|---|---|"]
        inputs, outputs = [total(r, "input_tokens") for r in rs], [total(r, "output_tokens") for r in rs]
        both = [a + b if a is not None and b is not None else None for a, b in zip(inputs, outputs)]
        for name, values, digits in (("Время, с", [r["seconds"] for r in rs], 2), ("Входные токены", inputs, 0),
                                     ("Выходные токены", outputs, 0), ("Всего токенов", both, 0)):
            values = [v for v in values if v is not None]
            cells = [f"{quantile(values, q):.{digits}f}".replace(".", ",") if values else "–" for q in (.5, .9, .95)]
            md.append(f"| {name} | " + " | ".join(cells) + " |")
        md.append("")
    md += ["## Стоимость", "", "| Модель | Запусков | Решено | Расходы на набор, ₽ | На решённую задачу, ₽ | В месяц, ₽ |", "|---|---|---|---|---|---|"]
    for m, s in stats.items():
        md.append(f"| {m} | {s['runs']} | {s['solved']} | {money(s['cost'])} | {money(s['per_task'])} | {money(s['month'])} |")
    md += ["", f"Месячный объём – {number(PLAN)} решённых задач. Фиксированные платежи за API – {fixed} ₽, поэтому полная стоимость задачи равна переменной.", ""]
    first_model, first = next((m, r) for m, rs in by_model.items() for r in rs if total(r, "output_tokens") is not None)
    t = tariffs["models"][first_model]
    cached = known(first, "cached_tokens")
    md += [f"**Пример расчёта.** {first_model}, {first['request_id']}, повтор {first['repeat']}: "
           f"({known(first, 'input_tokens') - cached} × {t['input']} + {cached} × {t['cached']} + {known(first, 'output_tokens')} × {t['output']}) / 1 000 000 × {rate} = {money(run_cost(first, t) * rate)} ₽.", ""]
    priced = {m: s for m, s in stats.items() if s["per_task"]}
    open_model = server["model"]
    if open_model in priced:
        cheapest = min(priced, key=lambda m: priced[m]["per_task"])
        md += ["## Свой сервер", "", "| Показатель | " + " | ".join(server["output_tokens_per_second"]) + " |", "|---|" + "---|" * len(server["output_tokens_per_second"])]
        variants = {n: server_stats(by_model[open_model], server, v) for n, v in server["output_tokens_per_second"].items()}
        be = lambda m, s: number(b) if (b := break_even(priced[m]["per_task"], s)) else "не окупается"
        for name, cell in (("Время сервера на решённую задачу, с", lambda s: f"{s['seconds']:.1f}".replace(".", ",")),
                           ("Предел мощности, задач в месяц", lambda s: number(s["capacity"])),
                           ("Постоянные расходы, ₽ в месяц", lambda s: money(s["fixed"])),
                           ("Переменные расходы на задачу, ₽", lambda s: money(s["variable"])),
                           (f"Окупается против {open_model} по API, задач", lambda s: be(open_model, s)),
                           (f"Окупается против самой дешёвой ({cheapest}), задач", lambda s: be(cheapest, s))):
            md.append(f"| {name} | " + " | ".join(cell(s) for s in variants.values()) + " |")
        md += ["", "Если точка окупаемости выше предела мощности, она учитывает покупку дополнительных серверов.", "", "![Расходы за месяц](cost-chart.svg)", ""]
        colors = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728"]
        lines = [(f"{m} (API)", c, lambda x, p=s["per_task"]: p * x + fixed) for c, (m, s) in zip(colors, priced.items())]
        lines += [(f"Сервер, {n}", c, lambda x, s=s: server_cost(x, s)) for c, (n, s) in zip(("#9467bd", "#8c564b"), variants.items())]
        caps = [(s["capacity"], c, f"Предел 1 сервера: {number(s['capacity'])}") for c, s in zip(("#9467bd", "#8c564b"), variants.values())]
        points = [(b, server_cost(b, s)) for s in variants.values() for m in {open_model, cheapest} if (b := break_even(priced[m]["per_task"], s))]
        top = max([PLAN * 10, *(c[0] * 3 for c in caps), *(p[0] * 2 for p in points)])
        (out / "cost-chart.svg").write_text(chart(lines, caps, points, top), encoding="utf-8")
    (out / "checkpoint3-results.md").write_text("\n".join(md), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", type=Path, default=DATA / "runs.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "docs")
    args = parser.parse_args()
    build(args.log, args.out)
    print("Готово:", args.out / "checkpoint3-results.md")
