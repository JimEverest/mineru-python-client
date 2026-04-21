import hashlib
import json
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from mineru_client import MinerUClient, MinerUError, PrecisionBundleResult, build_callback_checksum, verify_callback_signature


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, text=""):
        self.status_code = status_code
        self._json_data = json_data or {}
        self.text = text

    def json(self):
        return self._json_data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def _next(self, method, url):
        self.calls.append((method, url))
        key = (method, url)
        queue = self.responses.get(key)
        if not queue:
            raise AssertionError(f"Unexpected call: {method} {url}")
        return queue.pop(0)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        key = ("POST", url)
        queue = self.responses.get(key)
        if not queue:
            raise AssertionError(f"Unexpected POST {url}")
        return queue.pop(0)

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        key = ("GET", url)
        queue = self.responses.get(key)
        if not queue:
            raise AssertionError(f"Unexpected GET {url}")
        return queue.pop(0)

    def put(self, url, **kwargs):
        self.calls.append(("PUT", url, kwargs))
        key = ("PUT", url)
        queue = self.responses.get(key)
        if not queue:
            raise AssertionError(f"Unexpected PUT {url}")
        return queue.pop(0)


class MinerUTests(unittest.TestCase):
    def test_agent_local_file_upload_polls_until_done_and_downloads_markdown(self):
        file_path = Path("/tmp/example.pdf")
        file_path.write_bytes(b"fake pdf bytes")
        base_url = "https://mineru.net"
        task_id = "task-123"
        upload_url = "https://oss.example/upload.pdf"
        markdown_url = "https://cdn.example/result.md"
        session = FakeSession(
            {
                ("POST", f"{base_url}/api/v1/agent/parse/file"): [
                    FakeResponse(
                        json_data={
                            "code": 0,
                            "msg": "ok",
                            "data": {"task_id": task_id, "file_url": upload_url},
                        }
                    )
                ],
                ("PUT", upload_url): [FakeResponse(status_code=200)],
                ("GET", f"{base_url}/api/v1/agent/parse/{task_id}"): [
                    FakeResponse(json_data={"code": 0, "data": {"task_id": task_id, "state": "waiting-file"}}),
                    FakeResponse(json_data={"code": 0, "data": {"task_id": task_id, "state": "running"}}),
                    FakeResponse(
                        json_data={
                            "code": 0,
                            "data": {
                                "task_id": task_id,
                                "state": "done",
                                "markdown_url": markdown_url,
                            },
                        }
                    ),
                ],
                ("GET", markdown_url): [FakeResponse(text="# parsed markdown")],
            }
        )

        client = MinerUClient(session=session, base_url=base_url, poll_interval=0, timeout=5)

        result = client.agent_parse_local_file(file_path)

        self.assertEqual(result.task_id, task_id)
        self.assertEqual(result.state, "done")
        self.assertEqual(result.markdown_text, "# parsed markdown")
        put_call = next(call for call in session.calls if call[0] == "PUT")
        self.assertEqual(put_call[1], upload_url)

    def test_precision_local_html_uses_html_model_and_returns_zip_url(self):
        file_path = Path("/tmp/example.html")
        file_path.write_text("<html><body>Hello</body></html>", encoding="utf-8")
        base_url = "https://mineru.net"
        batch_id = "batch-123"
        upload_url = "https://oss.example/upload.html"
        zip_url = "https://cdn.example/result.zip"
        session = FakeSession(
            {
                ("POST", f"{base_url}/api/v4/file-urls/batch"): [
                    FakeResponse(
                        json_data={
                            "code": 0,
                            "msg": "ok",
                            "data": {"batch_id": batch_id, "file_urls": [upload_url]},
                        }
                    )
                ],
                ("PUT", upload_url): [FakeResponse(status_code=200)],
                ("GET", f"{base_url}/api/v4/extract-results/batch/{batch_id}"): [
                    FakeResponse(
                        json_data={
                            "code": 0,
                            "data": {
                                "batch_id": batch_id,
                                "extract_result": [
                                    {
                                        "file_name": "example.html",
                                        "state": "done",
                                        "full_zip_url": zip_url,
                                        "data_id": "example.html",
                                    }
                                ],
                            },
                        }
                    )
                ],
            }
        )
        client = MinerUClient(token="secret", session=session, base_url=base_url, poll_interval=0, timeout=5)

        result = client.precision_parse_local_files([file_path])

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].full_zip_url, zip_url)
        submit_kwargs = next(call[2] for call in session.calls if call[0] == "POST")
        self.assertEqual(submit_kwargs["json"]["model_version"], "MinerU-HTML")

    def test_agent_url_rejects_html(self):
        client = MinerUClient(session=FakeSession({}), poll_interval=0)
        with self.assertRaises(MinerUError):
            client.agent_parse_url("https://example.com/demo.html")

    def test_agent_local_missing_file_fails_before_network_call(self):
        client = MinerUClient(session=FakeSession({}), poll_interval=0)
        with self.assertRaises(MinerUError):
            client.agent_parse_local_file("/tmp/definitely-missing.pdf")

    def test_agent_markdown_download_http_failure_is_wrapped(self):
        file_path = Path("/tmp/example-download-failure.pdf")
        file_path.write_bytes(b"fake pdf bytes")
        base_url = "https://mineru.net"
        task_id = "task-456"
        upload_url = "https://oss.example/upload.pdf"
        markdown_url = "https://cdn.example/result.md"
        session = FakeSession(
            {
                ("POST", f"{base_url}/api/v1/agent/parse/file"): [
                    FakeResponse(json_data={"code": 0, "data": {"task_id": task_id, "file_url": upload_url}})
                ],
                ("PUT", upload_url): [FakeResponse(status_code=200)],
                ("GET", f"{base_url}/api/v1/agent/parse/{task_id}"): [
                    FakeResponse(json_data={"code": 0, "data": {"task_id": task_id, "state": "done", "markdown_url": markdown_url}})
                ],
                ("GET", markdown_url): [FakeResponse(status_code=500)],
            }
        )
        client = MinerUClient(session=session, base_url=base_url, poll_interval=0, timeout=5)

        with self.assertRaises(MinerUError):
            client.agent_parse_local_file(file_path)

    def test_precision_duplicate_basenames_get_unique_data_ids(self):
        with TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            file_a = base / "a" / "same.pdf"
            file_b = base / "b" / "same.pdf"
            file_a.parent.mkdir(parents=True)
            file_b.parent.mkdir(parents=True)
            file_a.write_bytes(b"a")
            file_b.write_bytes(b"b")
            base_url = "https://mineru.net"
            batch_id = "batch-dupe"
            session = FakeSession(
                {
                    ("POST", f"{base_url}/api/v4/file-urls/batch"): [
                        FakeResponse(json_data={"code": 0, "data": {"batch_id": batch_id, "file_urls": ["https://oss.example/1", "https://oss.example/2"]}})
                    ],
                    ("PUT", "https://oss.example/1"): [FakeResponse(status_code=200)],
                    ("PUT", "https://oss.example/2"): [FakeResponse(status_code=200)],
                    ("GET", f"{base_url}/api/v4/extract-results/batch/{batch_id}"): [
                        FakeResponse(json_data={"code": 0, "data": {"batch_id": batch_id, "extract_result": [
                            {"file_name": "same.pdf", "state": "done", "full_zip_url": "https://cdn.example/1.zip", "data_id": "0:same.pdf"},
                            {"file_name": "same.pdf", "state": "done", "full_zip_url": "https://cdn.example/2.zip", "data_id": "1:same.pdf"}
                        ]}})
                    ],
                }
            )
            client = MinerUClient(token="secret", session=session, base_url=base_url, poll_interval=0, timeout=5)

            result = client.precision_parse_local_files([file_a, file_b])

            self.assertEqual(len(result), 2)
            submit_kwargs = next(call[2] for call in session.calls if call[0] == "POST")
            data_ids = [item["data_id"] for item in submit_kwargs["json"]["files"]]
            self.assertEqual(data_ids, ["0:same.pdf", "1:same.pdf"])

    def test_request_timeout_is_passed_to_http_calls(self):
        file_path = Path("/tmp/example-timeout.pdf")
        file_path.write_bytes(b"fake pdf bytes")
        base_url = "https://mineru.net"
        task_id = "task-timeout"
        upload_url = "https://oss.example/upload-timeout.pdf"
        markdown_url = "https://cdn.example/result-timeout.md"
        session = FakeSession(
            {
                ("POST", f"{base_url}/api/v1/agent/parse/file"): [FakeResponse(json_data={"code": 0, "data": {"task_id": task_id, "file_url": upload_url}})],
                ("PUT", upload_url): [FakeResponse(status_code=200)],
                ("GET", f"{base_url}/api/v1/agent/parse/{task_id}"): [FakeResponse(json_data={"code": 0, "data": {"task_id": task_id, "state": "done", "markdown_url": markdown_url}})],
                ("GET", markdown_url): [FakeResponse(text="# ok")],
            }
        )
        client = MinerUClient(session=session, base_url=base_url, poll_interval=0, timeout=5, request_timeout=17)

        client.agent_parse_local_file(file_path)

        post_call = next(call for call in session.calls if call[0] == "POST")
        put_call = next(call for call in session.calls if call[0] == "PUT")
        get_call = next(call for call in session.calls if call[0] == "GET")
        self.assertEqual(post_call[2]["timeout"], 17)
        self.assertEqual(put_call[2]["timeout"], 17)
        self.assertEqual(get_call[2]["timeout"], 17)

    def test_precision_bundle_downloads_zip_extracts_and_exposes_paths(self):
        with TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            pdf_path = base / "sample.pdf"
            pdf_path.write_bytes(b"pdf")
            base_url = "https://mineru.net"
            batch_id = "batch-bundle"
            upload_url = "https://oss.example/upload-bundle.pdf"
            zip_url = "https://cdn.example/result-bundle.zip"
            bundle_bytes_path = base / "fixture.zip"
            with zipfile.ZipFile(bundle_bytes_path, "w") as zf:
                zf.writestr("nested/full.md", "# hello")
                zf.writestr("nested/full.html", "<h1>hello</h1>")
                zf.writestr("nested/layout.json", '{"ok": true}')
            session = FakeSession(
                {
                    ("POST", f"{base_url}/api/v4/file-urls/batch"): [
                        FakeResponse(json_data={"code": 0, "data": {"batch_id": batch_id, "file_urls": [upload_url]}})
                    ],
                    ("PUT", upload_url): [FakeResponse(status_code=200)],
                    ("GET", f"{base_url}/api/v4/extract-results/batch/{batch_id}"): [
                        FakeResponse(json_data={"code": 0, "data": {"batch_id": batch_id, "extract_result": [
                            {"file_name": "sample.pdf", "state": "done", "full_zip_url": zip_url, "data_id": "0:sample.pdf"}
                        ]}})
                    ],
                    ("GET", zip_url): [FakeResponse(text=bundle_bytes_path.read_bytes().decode("latin1"))],
                }
            )
            session.responses[("GET", zip_url)][0].content = bundle_bytes_path.read_bytes()
            client = MinerUClient(token="secret", session=session, base_url=base_url, poll_interval=0, timeout=5)

            bundle = client.precision_parse_local_bundle(pdf_path, output_dir=base / "out")

            self.assertIsInstance(bundle, PrecisionBundleResult)
            self.assertTrue(bundle.zip_path.exists())
            self.assertTrue(bundle.extract_dir.exists())
            self.assertEqual(bundle.markdown_path.name, "full.md")
            self.assertEqual(bundle.html_path.name, "full.html")
            self.assertEqual(bundle.layout_path.name, "layout.json")
            self.assertEqual(bundle.markdown_path.read_text(), "# hello")

    def test_precision_bundle_rejects_zip_slip_entries(self):
        with TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            zip_path = base / "bad.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("../evil.txt", "boom")
            session = FakeSession({})
            session.get = lambda url, **kwargs: type("Resp", (), {"content": zip_path.read_bytes(), "status_code": 200, "raise_for_status": lambda self: None})()
            client = MinerUClient(token="secret", session=session)
            task = type("Task", (), {"full_zip_url": "https://cdn.example/bad.zip", "data_id": "demo", "file_name": "demo.pdf"})()

            with self.assertRaises(MinerUError):
                client.download_precision_bundle(task, output_dir=base / "out")

    def test_callback_signature_helpers_match_mineru_scheme(self):
        uid = "user-123"
        seed = "seed-xyz"
        content = json.dumps({"task_id": "abc", "state": "done"}, separators=(",", ":"), ensure_ascii=False)
        expected = hashlib.sha256((uid + seed + content).encode("utf-8")).hexdigest()

        self.assertEqual(build_callback_checksum(uid, seed, content), expected)
        self.assertTrue(verify_callback_signature(uid, seed, content, expected))
        self.assertFalse(verify_callback_signature(uid, seed, content, "bad"))


if __name__ == "__main__":
    unittest.main()
