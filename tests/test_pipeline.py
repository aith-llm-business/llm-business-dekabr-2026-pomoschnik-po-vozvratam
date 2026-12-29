import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pipeline
import report
from context_builder import DATA, ContextBuilder

TARIFF = {"input": 1.0, "cached": 0.1, "output": 10.0}
GOOD = '{"decision": "accept", "rules": ["1.2"], "draft": "Можно вернуть."}'


def reply(content):
    return 200, {"choices": [{"message": {"content": content}}],
                 "usage": {"prompt_tokens": 1000, "completion_tokens": 100,
                           "prompt_tokens_details": {"cached_tokens": 400}}}


class FakeApi(BaseHTTPRequestHandler):
    queue = []

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        code, body = self.queue.pop(0)
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *args):
        pass


class PipelineTest(unittest.TestCase):
    """Модель заменена локальной заглушкой, внешних запросов нет."""

    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeApi)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.old = {k: os.environ.get(k) for k in ("OPENAI_BASE_URL", "OPENAI_API_KEY")}
        os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{cls.server.server_port}"
        os.environ["OPENAI_API_KEY"] = "test"
        cls.builder = ContextBuilder()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        for key, value in cls.old.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)

    def run_with(self, *replies):
        FakeApi.queue = list(replies)
        return pipeline.run_task(self.builder, "m", "Футболка, заказ 1001", "2026-12-24", pause=0)

    def test_success_and_cost(self):
        run = self.run_with(reply("```json\n" + GOOD + "\n```"))
        self.assertEqual(run["status"], "ok")
        self.assertTrue(pipeline.is_solved(run, ["accept"]))
        self.assertFalse(pipeline.is_solved(run, ["reject"]))
        # 600 обычных + 400 из кэша + 100 выходных
        self.assertAlmostEqual(report.run_cost(run, TARIFF), (600 + 40 + 1000) / 1e6)
        fields = pipeline.cost_fields(run, TARIFF, 80)
        self.assertEqual(fields["n_calls"], len(run["calls"]))
        self.assertAlmostEqual(fields["cost_usd"], 0.00164)
        self.assertAlmostEqual(fields["cost_rub"], 0.1312)
        self.assertIsNone(pipeline.cost_fields(run, None, 80)["cost_rub"])

    def test_bad_format_is_retried_and_paid(self):
        run = self.run_with(reply("не JSON"), reply(GOOD))
        self.assertEqual((run["status"], len(run["calls"])), ("ok", 2))
        self.assertEqual(report.total(run, "input_tokens"), 2000)

    def test_server_errors_end_with_error(self):
        run = self.run_with((500, {}), (500, {}), (500, {}))
        self.assertEqual((run["status"], len(run["calls"])), ("error", 3))
        self.assertIsNone(report.total(run, "input_tokens"))
        self.assertFalse(pipeline.is_solved(run, ["accept"]))

    def test_bad_request_is_not_retried(self):
        self.assertEqual(len(self.run_with((400, {}))["calls"]), 1)

    def test_no_access_stops_run(self):
        with self.assertRaises(pipeline.StopRun):
            self.run_with((402, {}))

    def test_rule_outside_context_is_not_solved(self):
        run = self.run_with(reply(GOOD.replace("1.2", "9.9")))
        self.assertFalse(pipeline.is_solved(run, ["accept"]))


class ReportTest(unittest.TestCase):
    def test_decisions_cover_all_requests(self):
        ids = [json.loads(x)["id"] for x in (DATA / "requests.jsonl").read_text(encoding="utf-8").splitlines()]
        decisions = json.loads((DATA / "decisions.json").read_text(encoding="utf-8"))
        self.assertEqual(ids, list(decisions))
        self.assertTrue(all(set(v) <= set(pipeline.DECISIONS) and v for v in decisions.values()))

    def test_quantile(self):
        self.assertEqual(report.quantile([4, 1, 3, 2], 0.5), 2.5)
        self.assertAlmostEqual(report.quantile(range(101), 0.95), 95)

    def test_break_even(self):
        s = {"fixed": 1000, "variable": 1, "capacity": 600}
        self.assertEqual(report.break_even(3, s), 500)
        self.assertLessEqual(report.server_cost(500, s), 3 * 500)
        self.assertGreater(report.server_cost(499, s), 3 * 499)
        self.assertIsNone(report.break_even(2, s))
        self.assertIsNone(report.break_even(1, s))

    def test_report_is_built(self):
        call = {"input_tokens": 1500, "cached_tokens": 0, "output_tokens": 300, "error": None}
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            rows = [{"model": m, "request_id": "R01", "repeat": i, "status": "ok", "seconds": 1 + i,
                     "calls": [call], "solved": i > 1}
                    for m in json.loads((DATA / "tariffs.json").read_text(encoding="utf-8"))["models"] for i in range(1, 4)]
            log = folder / "log.jsonl"
            log.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
            report.build(log, folder)
            self.assertIn("Свой сервер", (folder / "checkpoint3-results.md").read_text(encoding="utf-8"))
            self.assertTrue((folder / "cost-chart.svg").read_text(encoding="utf-8").endswith("</svg>"))
            keep = os.environ.get("KEEP_REPORT")
            if keep:
                for name in ("checkpoint3-results.md", "cost-chart.svg"):
                    Path(keep, name).write_bytes((folder / name).read_bytes())


if __name__ == "__main__":
    unittest.main()
