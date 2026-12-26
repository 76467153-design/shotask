from __future__ import annotations

import base64
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import shotask


@contextmanager
def temp_test_dir():
    """一个不依赖 tempfile.TemporaryDirectory 的小临时目录。

    后者会给目录设置 0700 的权限；本测试运行在受限 Windows 沙盒里时，
    新建目录可能因此失去访问权。这里用普通权限创建，测试结束后清理。
    """
    path = Path(tempfile.gettempdir()) / ("shotask-test-" + uuid.uuid4().hex)
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


class FakeVisionHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 (stdlib name)
        length = int(self.headers.get("Content-Length") or 0)
        body_text = self.rfile.read(length).decode("utf-8")
        self.server.requests_seen.append(  # type: ignore[attr-defined]
            {"path": self.path, "headers": dict(self.headers), "body": json.loads(body_text)}
        )
        if self.server.response_status == 200:  # type: ignore[attr-defined]
            payload = {"choices": [{"message": {"role": "assistant", "content": "模型结果"}}]}
        else:
            payload = {"error": {"message": "invalid test key"}}
        data = json.dumps(payload).encode("utf-8")
        self.send_response(self.server.response_status)  # type: ignore[attr-defined]
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        return


class ImageTests(unittest.TestCase):
    def test_image_is_resized_and_becomes_png_data_url(self) -> None:
        image = Image.new("RGBA", (3000, 1500), (255, 0, 0, 255))
        url = shotask.image_to_data_url(image, max_side=1200)
        self.assertTrue(url.startswith("data:image/png;base64,"))
        raw = base64.b64decode(url.split(",", 1)[1])
        result = Image.open(io.BytesIO(raw))
        result.load()
        self.assertEqual(result.size, (1200, 600))
        self.assertEqual(result.mode, "RGB")

    def test_transparent_pixels_become_white(self) -> None:
        image = Image.new("RGBA", (2, 2), (0, 0, 0, 0))
        url = shotask.image_to_data_url(image)
        raw = base64.b64decode(url.split(",", 1)[1])
        result = Image.open(io.BytesIO(raw)).convert("RGB")
        self.assertEqual(result.getpixel((0, 0)), (255, 255, 255))

    def test_payload_uses_openai_compatible_content_parts(self) -> None:
        payload = shotask.build_payload("提示词", "data:image/png;base64,abc", "fake-vl")
        self.assertEqual(payload["model"], "fake-vl")
        content = payload["messages"][0]["content"]
        self.assertEqual(content[0], {"type": "text", "text": "提示词"})
        self.assertEqual(
            content[1], {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}}
        )


class ModeTests(unittest.TestCase):
    def test_extract_with_translation_mode_exists(self) -> None:
        mode = shotask.MODES["extract_zh"]
        self.assertEqual(mode.label, "提取文字（翻译为中文）")
        self.assertIn("翻译成中文", mode.prompt)
        self.assertIn("原文", mode.prompt)
        self.assertIn("中文翻译", mode.prompt)


class ConfigTests(unittest.TestCase):
    def test_missing_file_has_helpful_error(self) -> None:
        with temp_test_dir() as temp_dir:
            with self.assertRaises(shotask.ConfigError):
                shotask.load_config(Path(temp_dir) / "missing.json")

    def test_loads_file_values_and_env_override(self) -> None:
        with temp_test_dir() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "api_base": "https://example.test/v1",
                        "model": "file-model",
                        "api_key": "file-key",
                        "timeout_seconds": 12,
                        "max_image_side": 800,
                    }
                ),
                encoding="utf-8",
            )
            config = shotask.load_config(config_path)
            self.assertEqual(config.model, "file-model")
            self.assertEqual(config.timeout_seconds, 12)
            self.assertEqual(config.max_image_side, 800)

            with mock.patch.dict(
                os.environ,
                {"SHOTASK_API_KEY": "env-key", "SHOTASK_MODEL": "env-model"},
                clear=False,
            ):
                overridden = shotask.load_config(config_path)
            self.assertEqual(overridden.api_key, "env-key")
            self.assertEqual(overridden.model, "env-model")

    def test_empty_key_is_rejected(self) -> None:
        with temp_test_dir() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "api_base": "https://example.test/v1",
                        "model": "vl-model",
                        "api_key": "",
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(shotask.ConfigError):
                shotask.load_config(config_path)

    def test_chat_completions_url(self) -> None:
        self.assertEqual(
            shotask.chat_completions_url("https://example.test/v1"),
            "https://example.test/v1/chat/completions",
        )
        self.assertEqual(
            shotask.chat_completions_url("https://example.test/v1/chat/completions"),
            "https://example.test/v1/chat/completions",
        )
        with self.assertRaises(shotask.ConfigError):
            shotask.chat_completions_url("example.test/v1")


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = HTTPServer(("127.0.0.1", 0), FakeVisionHandler)
        self.server.requests_seen = []  # type: ignore[attr-defined]
        self.server.response_status = 200  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}/v1"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_successful_vision_call(self) -> None:
        config = shotask.AppConfig(
            api_base=self.base_url,
            model="fake-vl",
            api_key="sk-test",
            timeout_seconds=5,
            max_image_side=200,
        )
        result = shotask.call_vision_api(Image.new("RGB", (80, 40), "white"), "summary", config)
        self.assertEqual(result, "模型结果")

        request = self.server.requests_seen[0]  # type: ignore[attr-defined]
        self.assertEqual(request["path"], "/v1/chat/completions")
        self.assertEqual(request["headers"].get("Authorization"), "Bearer sk-test")
        self.assertEqual(request["body"]["model"], "fake-vl")
        content = request["body"]["messages"][0]["content"]
        self.assertEqual(content[0]["text"], shotask.MODES["summary"].prompt)
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_http_error_includes_status(self) -> None:
        self.server.response_status = 401  # type: ignore[attr-defined]
        config = shotask.AppConfig(
            api_base=self.base_url,
            model="fake-vl",
            api_key="sk-bad",
            timeout_seconds=5,
            max_image_side=200,
        )
        with self.assertRaises(shotask.ApiError) as context:
            shotask.call_vision_api(Image.new("RGB", (10, 10), "white"), "extract", config)
        self.assertIn("401", str(context.exception))
        self.assertIn("API Key", str(context.exception))

    def test_extract_text_handles_list_content(self) -> None:
        data = {"choices": [{"message": {"content": [{"type": "text", "text": "第一段"}]}}]}
        self.assertEqual(shotask.extract_response_text(data), "第一段")
        with self.assertRaises(shotask.ApiError):
            shotask.extract_response_text({"choices": []})


if __name__ == "__main__":
    unittest.main()
