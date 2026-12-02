"""HTTP 桩服务 / 客户端与 CLI 入口测试。"""

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ancient_punct.cli import main as cli_main  # noqa: E402
from ancient_punct.stub import (  # noqa: E402
    ModelClient,
    ModelServiceError,
    StubHandler,
    StubPunctuationModel,
    serve_stub,
)

DATA = Path(__file__).resolve().parent.parent / "data"


class TestHttpStub(unittest.TestCase):
    server: ThreadingHTTPServer = None
    thread: threading.Thread = None
    port: int = 0

    @classmethod
    def setUpClass(cls):
        cls.server = serve_stub("127.0.0.1", 0, data_dir=DATA)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.client = ModelClient(f"http://127.0.0.1:{cls.port}", timeout=10)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def test_health(self):
        h = self.client.health()
        self.assertTrue(h["ok"])
        self.assertEqual(h["service"], "guwen-punct-stub")

    def test_punctuate_sample_over_http(self):
        raw = (DATA / "samples" / "caogui.txt").read_text(encoding="utf-8").strip()
        out = self.client.punctuate(raw)
        self.assertIn("⟦人⟧曹刿⟦/人⟧", out)
        self.assertIn("“", out)

    def test_punctuate_arbitrary_text_rule_fallback(self):
        out = self.client.punctuate("孔子曰仁")
        self.assertIn("孔子", out)
        # 返回内容必须是字符串且不含服务端错误
        self.assertIsInstance(out, str)

    def test_empty_text_returns_400(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/punctuate",
            data=json.dumps({"text": "  "}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(cm.exception.code, 400)

    def test_client_connection_error(self):
        dead = ModelClient("http://127.0.0.1:1", timeout=2)  # 1 端口通常拒绝
        with self.assertRaises(ModelServiceError):
            dead.punctuate("x")

    def test_handler_class_has_model(self):
        self.assertIsInstance(StubHandler.model, StubPunctuationModel)


class TestCli(unittest.TestCase):
    def test_check_data_command(self):
        rc = cli_main(["--data-dir", str(DATA), "check-data"])
        self.assertEqual(rc, 0)

    def test_demo_inprocess_writes_outputs(self):
        with TemporaryDirectory() as tmp:
            rc = cli_main(["--data-dir", str(DATA), "demo",
                           "--out", tmp, "--no-color", "--no-mutations"])
            self.assertEqual(rc, 0)
            out = Path(tmp)
            self.assertTrue((out / "report.json").exists())
            self.assertTrue((out / "核对报告.html").exists())
            self.assertTrue((out / "hongmen.punctuated.txt").exists())
            report = json.loads((out / "report.json").read_text(encoding="utf-8"))
            self.assertTrue(report["all_accepted"])
            self.assertEqual(report["sample_count"], 6)

    def test_verify_command_on_draft(self):
        with TemporaryDirectory() as tmp:
            raw = DATA / "samples" / "hongmen.txt"
            ann = DATA / "stub_drafts" / "hongmen.annotated.txt"
            rc = cli_main(["--data-dir", str(DATA), "verify",
                           "--raw", str(raw), "--annotated", str(ann)])
            self.assertEqual(rc, 0)

    def test_verify_command_detects_bad_draft(self):
        with TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw.txt"
            bad = Path(tmp) / "bad.txt"
            raw.write_text("项羽曰", encoding="utf-8")
            bad.write_text("项羽道曰", encoding="utf-8")  # 私增「道」
            rc = cli_main(["--data-dir", str(DATA), "verify",
                           "--raw", str(raw), "--annotated", str(bad)])
            self.assertNotEqual(rc, 0)

    def test_mutate_demo_command(self):
        with TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "mut.json"
            rc = cli_main(["--data-dir", str(DATA), "mutate-demo",
                           "--out", str(out_json)])
            self.assertEqual(rc, 0)
            rows = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(all(r["all_detected"] for r in rows))


if __name__ == "__main__":
    unittest.main(verbosity=2)
