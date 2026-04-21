from __future__ import annotations

import hashlib
import hmac
import mimetypes
import os
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import requests


class MinerUError(RuntimeError):
    pass


@dataclass
class AgentTaskResult:
    task_id: str
    state: str
    markdown_url: str | None = None
    markdown_text: str | None = None
    err_code: int | None = None
    err_msg: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class PrecisionTaskResult:
    file_name: str
    state: str
    data_id: str | None = None
    full_zip_url: str | None = None
    err_msg: str | None = None
    extract_progress: dict[str, Any] | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class PrecisionBundleResult:
    task: PrecisionTaskResult
    zip_path: Path
    extract_dir: Path
    markdown_path: Path | None = None
    html_path: Path | None = None
    layout_path: Path | None = None
    content_list_path: Path | None = None
    model_path: Path | None = None


class MinerUClient:
    def __init__(
        self,
        token: str | None = None,
        *,
        session: requests.Session | Any | None = None,
        base_url: str = "https://mineru.net",
        poll_interval: float = 3.0,
        timeout: float = 300.0,
        request_timeout: float = 60.0,
    ) -> None:
        self.token = token
        self.session = session or requests.Session()
        self.base_url = base_url.rstrip("/")
        self.poll_interval = poll_interval
        self.timeout = timeout
        self.request_timeout = request_timeout

    def agent_parse_url(
        self,
        url: str,
        *,
        file_name: str | None = None,
        language: str = "ch",
        page_range: str | None = None,
        enable_table: bool = True,
        is_ocr: bool = False,
        enable_formula: bool = True,
        download_markdown: bool = True,
    ) -> AgentTaskResult:
        if self._is_html_name(file_name or url):
            raise MinerUError("Agent Lightweight API does not support HTML; use precision_parse_url(..., model_version='MinerU-HTML').")
        payload = {
            "url": url,
            "language": language,
            "enable_table": enable_table,
            "is_ocr": is_ocr,
            "enable_formula": enable_formula,
        }
        if file_name:
            payload["file_name"] = file_name
        if page_range:
            payload["page_range"] = page_range
        response = self._request("post", f"{self.base_url}/api/v1/agent/parse/url", json=payload)
        data = self._parse_json(response)
        task_id = self._require_ok(data).get("task_id")
        if not task_id:
            raise MinerUError("Missing task_id in Agent URL response")
        return self.wait_for_agent_task(task_id, download_markdown=download_markdown)

    def agent_parse_local_file(
        self,
        file_path: str | os.PathLike[str],
        *,
        language: str = "ch",
        page_range: str | None = None,
        enable_table: bool = True,
        is_ocr: bool = False,
        enable_formula: bool = True,
        download_markdown: bool = True,
    ) -> AgentTaskResult:
        path = Path(file_path)
        self._validate_local_file(path)
        if self._is_html_name(path.name):
            raise MinerUError("Agent Lightweight API does not support HTML uploads; use precision_parse_local_files(...).")
        payload = {
            "file_name": path.name,
            "language": language,
            "enable_table": enable_table,
            "is_ocr": is_ocr,
            "enable_formula": enable_formula,
        }
        if page_range:
            payload["page_range"] = page_range
        response = self._request("post", f"{self.base_url}/api/v1/agent/parse/file", json=payload)
        result = self._require_ok(self._parse_json(response))
        task_id = result.get("task_id")
        upload_url = result.get("file_url")
        if not task_id or not upload_url:
            raise MinerUError("Missing task_id or file_url in Agent file response")
        self._put_file(upload_url, path)
        return self.wait_for_agent_task(task_id, download_markdown=download_markdown)

    def wait_for_agent_task(self, task_id: str, *, download_markdown: bool = True) -> AgentTaskResult:
        deadline = time.monotonic() + self.timeout
        while True:
            response = self._request("get", f"{self.base_url}/api/v1/agent/parse/{task_id}")
            payload = self._require_ok(self._parse_json(response))
            state = payload.get("state")
            if state == "done":
                markdown_url = payload.get("markdown_url")
                markdown_text = None
                if download_markdown and markdown_url:
                    self._ensure_https_url(markdown_url, "markdown_url")
                    markdown_response = self._request("get", markdown_url)
                    markdown_text = markdown_response.text
                return AgentTaskResult(
                    task_id=payload.get("task_id", task_id),
                    state=state,
                    markdown_url=markdown_url,
                    markdown_text=markdown_text,
                    raw=payload,
                )
            if state == "failed":
                raise MinerUError(payload.get("err_msg") or "Agent task failed")
            if time.monotonic() > deadline:
                raise MinerUError(f"Timed out waiting for Agent task {task_id}; last state={state}")
            time.sleep(self.poll_interval)

    def precision_parse_url(
        self,
        url: str,
        *,
        model_version: str | None = None,
        language: str = "ch",
        page_ranges: str | None = None,
        enable_table: bool = True,
        is_ocr: bool = False,
        enable_formula: bool = True,
        data_id: str | None = None,
        callback: str | None = None,
        seed: str | None = None,
        extra_formats: list[str] | None = None,
        no_cache: bool = False,
        cache_tolerance: int = 900,
        wait: bool = True,
    ) -> dict[str, Any] | PrecisionTaskResult:
        self._ensure_token()
        chosen_model = model_version or self._guess_model_version(url)
        payload: dict[str, Any] = {
            "url": url,
            "model_version": chosen_model,
            "language": language,
            "enable_table": enable_table,
            "is_ocr": is_ocr,
            "enable_formula": enable_formula,
            "no_cache": no_cache,
            "cache_tolerance": cache_tolerance,
        }
        if page_ranges:
            payload["page_ranges"] = page_ranges
        if data_id:
            payload["data_id"] = data_id
        if callback:
            payload["callback"] = callback
        if seed:
            payload["seed"] = seed
        if extra_formats:
            payload["extra_formats"] = extra_formats
        response = self._request(
            "post",
            f"{self.base_url}/api/v4/extract/task",
            headers=self._auth_headers(),
            json=payload,
        )
        result = self._require_ok(self._parse_json(response))
        task_id = result.get("task_id")
        if not task_id:
            raise MinerUError("Missing task_id in precision URL response")
        if not wait:
            return {"task_id": task_id, "raw": result}
        return self.wait_for_precision_task(task_id)

    def precision_parse_local_files(
        self,
        file_paths: Iterable[str | os.PathLike[str]],
        *,
        model_version: str | None = None,
        language: str = "ch",
        enable_table: bool = True,
        enable_formula: bool = True,
        is_ocr: bool = False,
        page_ranges: str | None = None,
        callback: str | None = None,
        seed: str | None = None,
        extra_formats: list[str] | None = None,
        wait: bool = True,
    ) -> list[PrecisionTaskResult] | dict[str, Any]:
        self._ensure_token()
        paths = [Path(p) for p in file_paths]
        if not paths:
            raise MinerUError("At least one file is required")
        for path in paths:
            self._validate_local_file(path)
        inferred_model = model_version or self._guess_batch_model_version(paths)
        if inferred_model == "MinerU-HTML":
            if is_ocr:
                raise MinerUError("is_ocr is not applicable to HTML precision uploads")
            if page_ranges:
                raise MinerUError("page_ranges is not applicable to HTML precision uploads")
        files = [{"name": path.name, "data_id": f"{index}:{path.name}"} for index, path in enumerate(paths)]
        payload: dict[str, Any] = {
            "files": files,
            "model_version": inferred_model,
            "language": language,
            "enable_table": enable_table,
            "enable_formula": enable_formula,
            "extra_formats": extra_formats or [],
        }
        if inferred_model != "MinerU-HTML":
            payload["files"] = []
            for index, path in enumerate(paths):
                item: dict[str, Any] = {"name": path.name, "data_id": f"{index}:{path.name}"}
                if is_ocr:
                    item["is_ocr"] = True
                if page_ranges:
                    item["page_ranges"] = page_ranges
                payload["files"].append(item)
        if callback:
            payload["callback"] = callback
        if seed:
            payload["seed"] = seed
        response = self._request(
            "post",
            f"{self.base_url}/api/v4/file-urls/batch",
            headers=self._auth_headers(),
            json=payload,
        )
        result = self._require_ok(self._parse_json(response))
        batch_id = result.get("batch_id")
        upload_urls = result.get("file_urls") or []
        if not batch_id:
            raise MinerUError("Missing batch_id in precision file response")
        if len(upload_urls) != len(paths):
            raise MinerUError(f"Expected {len(paths)} upload URLs, got {len(upload_urls)}")
        for path, upload_url in zip(paths, upload_urls):
            self._put_file(upload_url, path)
        if not wait:
            return {"batch_id": batch_id, "upload_urls": upload_urls, "raw": result}
        return self.wait_for_precision_batch(batch_id)

    def precision_parse_local_bundle(
        self,
        file_path: str | os.PathLike[str],
        *,
        output_dir: str | os.PathLike[str],
        model_version: str | None = None,
        language: str = "ch",
        enable_table: bool = True,
        enable_formula: bool = True,
        is_ocr: bool = False,
        page_ranges: str | None = None,
        extra_formats: list[str] | None = None,
    ) -> PrecisionBundleResult:
        task = self.precision_parse_local_files(
            [file_path],
            model_version=model_version,
            language=language,
            enable_table=enable_table,
            enable_formula=enable_formula,
            is_ocr=is_ocr,
            page_ranges=page_ranges,
            extra_formats=extra_formats,
            wait=True,
        )[0]
        return self.download_precision_bundle(task, output_dir=output_dir)

    def precision_parse_local_directory_bundles(
        self,
        directory: str | os.PathLike[str],
        *,
        output_dir: str | os.PathLike[str],
        recursive: bool = True,
        language: str = "ch",
        enable_table: bool = True,
        enable_formula: bool = True,
        is_ocr: bool = False,
        page_ranges: str | None = None,
        extra_formats: list[str] | None = None,
    ) -> list[PrecisionBundleResult]:
        directory_path = Path(directory)
        output_dir_path = Path(output_dir)
        supported_paths = self._scan_supported_precision_files(
            directory_path,
            recursive=recursive,
            exclude_roots=[output_dir_path],
        )
        if not supported_paths:
            raise MinerUError(f"No supported MinerU files found in directory: {directory_path}")
        if any(self._is_html_name(path.name) for path in supported_paths) and (is_ocr or page_ranges):
            raise MinerUError("Directory batch mode cannot combine HTML files with is_ocr or page_ranges. Split HTML and non-HTML runs, or omit those options.")

        grouped_paths: dict[str, list[Path]] = {}
        for path in supported_paths:
            model_version = self._guess_batch_model_version([path])
            grouped_paths.setdefault(model_version, []).append(path)

        bundles: list[PrecisionBundleResult] = []
        for model_version, paths in grouped_paths.items():
            tasks = self.precision_parse_local_files(
                paths,
                model_version=model_version,
                language=language,
                enable_table=enable_table,
                enable_formula=enable_formula,
                is_ocr=is_ocr,
                page_ranges=page_ranges,
                extra_formats=extra_formats,
                wait=True,
            )
            bundles.extend(self.download_precision_bundles(tasks, output_dir=output_dir))
        return bundles

    def download_precision_bundles(
        self,
        tasks: Iterable[PrecisionTaskResult],
        *,
        output_dir: str | os.PathLike[str],
    ) -> list[PrecisionBundleResult]:
        return [self.download_precision_bundle(task, output_dir=output_dir) for task in tasks]

    def download_precision_bundle(
        self,
        task: PrecisionTaskResult,
        *,
        output_dir: str | os.PathLike[str],
        zip_name: str | None = None,
    ) -> PrecisionBundleResult:
        if not task.full_zip_url:
            raise MinerUError("Precision task does not contain full_zip_url")
        self._ensure_https_url(task.full_zip_url, "full_zip_url")
        output_root = Path(output_dir)
        output_root.mkdir(parents=True, exist_ok=True)
        safe_stem = self._safe_stem(task.data_id or task.file_name or "mineru_result")
        zip_path = output_root / (zip_name or f"{safe_stem}.zip")
        extract_dir = output_root / safe_stem
        download_to_path(task.full_zip_url, zip_path, session=self.session, request_timeout=self.request_timeout)
        if extract_dir.exists():
            shutil.rmtree(extract_dir)
        extract_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as zf:
            self._safe_extract_zip(zf, extract_dir)
        return PrecisionBundleResult(
            task=task,
            zip_path=zip_path,
            extract_dir=extract_dir,
            markdown_path=self._first_matching(extract_dir, "full.md"),
            html_path=self._first_matching(extract_dir, "full.html", "main.html"),
            layout_path=self._first_matching(extract_dir, "layout.json"),
            content_list_path=self._first_matching(extract_dir, "*content_list*.json"),
            model_path=self._first_matching(extract_dir, "*model*.json"),
        )

    def wait_for_precision_task(self, task_id: str) -> PrecisionTaskResult:
        deadline = time.monotonic() + self.timeout
        while True:
            response = self._request(
                "get",
                f"{self.base_url}/api/v4/extract/task/{task_id}",
                headers=self._auth_headers(),
            )
            payload = self._require_ok(self._parse_json(response))
            state = payload.get("state")
            if state == "done":
                return PrecisionTaskResult(
                    file_name=payload.get("data_id") or task_id,
                    state=state,
                    data_id=payload.get("data_id"),
                    full_zip_url=payload.get("full_zip_url"),
                    extract_progress=payload.get("extract_progress"),
                    raw=payload,
                )
            if state == "failed":
                raise MinerUError(payload.get("err_msg") or "Precision task failed")
            if time.monotonic() > deadline:
                raise MinerUError(f"Timed out waiting for precision task {task_id}; last state={state}")
            time.sleep(self.poll_interval)

    def wait_for_precision_batch(self, batch_id: str) -> list[PrecisionTaskResult]:
        deadline = time.monotonic() + self.timeout
        while True:
            response = self._request(
                "get",
                f"{self.base_url}/api/v4/extract-results/batch/{batch_id}",
                headers=self._auth_headers(),
            )
            payload = self._require_ok(self._parse_json(response))
            items = payload.get("extract_result") or []
            states = [item.get("state") for item in items]
            if items and all(state == "done" for state in states):
                return [self._precision_item_from_batch(item) for item in items]
            failures = [item for item in items if item.get("state") == "failed"]
            if failures:
                raise MinerUError(failures[0].get("err_msg") or "Precision batch task failed")
            if time.monotonic() > deadline:
                raise MinerUError(f"Timed out waiting for precision batch {batch_id}; last states={states}")
            time.sleep(self.poll_interval)

    def _precision_item_from_batch(self, item: dict[str, Any]) -> PrecisionTaskResult:
        return PrecisionTaskResult(
            file_name=item.get("file_name", ""),
            state=item.get("state", "unknown"),
            data_id=item.get("data_id"),
            full_zip_url=item.get("full_zip_url"),
            err_msg=item.get("err_msg"),
            extract_progress=item.get("extract_progress"),
            raw=item,
        )

    def _put_file(self, upload_url: str, path: Path) -> None:
        self._ensure_https_url(upload_url, "upload_url")
        with path.open("rb") as handle:
            response = self._request("put", upload_url, data=handle)
        status_code = getattr(response, "status_code", 0)
        if status_code not in (200, 201):
            raise MinerUError(f"Upload failed for {path.name}: HTTP {status_code}")

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        caller = getattr(self.session, method)
        try:
            response = caller(url, timeout=self.request_timeout, **kwargs)
            if hasattr(response, "raise_for_status"):
                response.raise_for_status()
            return response
        except Exception as exc:
            raise MinerUError(f"{method.upper()} {url} failed: {exc}") from exc

    def _validate_local_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            raise MinerUError(f"Local file not found: {path}")

    def _validate_local_directory(self, path: Path) -> None:
        if not path.exists() or not path.is_dir():
            raise MinerUError(f"Local directory not found: {path}")

    @staticmethod
    def _ensure_https_url(url: str, field_name: str) -> None:
        if not url.lower().startswith("https://"):
            raise MinerUError(f"{field_name} must be an https URL: {url}")

    @staticmethod
    def _safe_stem(value: str) -> str:
        return "".join(char if char.isalnum() or char in ("-", "_", ".") else "_" for char in value).strip("._") or "mineru_result"

    @staticmethod
    def _first_existing(*paths: Path) -> Path | None:
        for path in paths:
            if path.exists():
                return path
        return None

    @staticmethod
    def _first_matching(root: Path, *patterns: str) -> Path | None:
        matches: list[Path] = []
        for pattern in patterns:
            matches.extend(root.rglob(pattern))
        matches = sorted({path for path in matches})
        return matches[0] if matches else None

    def _scan_supported_precision_files(
        self,
        directory: Path,
        *,
        recursive: bool = True,
        exclude_roots: Iterable[Path] | None = None,
    ) -> list[Path]:
        self._validate_local_directory(directory)
        iterator = directory.rglob("*") if recursive else directory.glob("*")
        supported_suffixes = {
            ".pdf", ".doc", ".docx", ".ppt", ".pptx",
            ".png", ".jpg", ".jpeg", ".jp2", ".webp", ".gif", ".bmp",
            ".html", ".htm",
        }
        exclude_resolved = [path.resolve() for path in (exclude_roots or [])]
        paths = [
            path for path in iterator
            if path.is_file()
            and path.suffix.lower() in supported_suffixes
            and not self._is_within_any(path, exclude_resolved)
        ]
        return sorted(paths)

    @staticmethod
    def _is_within_any(path: Path, roots: Iterable[Path]) -> bool:
        path_resolved = path.resolve()
        for root in roots:
            try:
                if os.path.commonpath([str(root), str(path_resolved)]) == str(root):
                    return True
            except ValueError:
                continue
        return False

    @staticmethod
    def _safe_extract_zip(zip_file: zipfile.ZipFile, destination: Path) -> None:
        destination_resolved = destination.resolve()
        for member in zip_file.infolist():
            member_path = (destination / member.filename).resolve()
            if os.path.commonpath([str(destination_resolved), str(member_path)]) != str(destination_resolved):
                raise MinerUError(f"Unsafe zip entry detected: {member.filename}")
        zip_file.extractall(destination)

    def _require_ok(self, response_json: dict[str, Any]) -> dict[str, Any]:
        code = response_json.get("code")
        if code != 0:
            raise MinerUError(response_json.get("msg") or f"MinerU error code {code}")
        return response_json.get("data", {})

    def _parse_json(self, response: Any) -> dict[str, Any]:
        if hasattr(response, "raise_for_status"):
            response.raise_for_status()
        return response.json()

    def _auth_headers(self) -> dict[str, str]:
        self._ensure_token()
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    def _ensure_token(self) -> None:
        if not self.token:
            raise MinerUError("This operation requires a MinerU API token")

    @staticmethod
    def _is_html_name(name: str | None) -> bool:
        if not name:
            return False
        return str(name).lower().split("?", 1)[0].endswith((".html", ".htm"))

    def _guess_model_version(self, url_or_name: str) -> str:
        if self._is_html_name(url_or_name):
            return "MinerU-HTML"
        return "vlm"

    def _guess_batch_model_version(self, paths: Iterable[Path]) -> str:
        suffixes = {path.suffix.lower() for path in paths}
        if suffixes and suffixes.issubset({".html", ".htm"}):
            return "MinerU-HTML"
        if ".html" in suffixes or ".htm" in suffixes:
            raise MinerUError("HTML files cannot be mixed with non-HTML files in one precision batch because model_version must be uniform.")
        return "vlm"


def download_to_path(
    url: str,
    destination: str | os.PathLike[str],
    session: requests.Session | Any | None = None,
    request_timeout: float = 60.0,
) -> Path:
    sess = session or requests.Session()
    response = sess.get(url, timeout=request_timeout)
    if hasattr(response, "raise_for_status"):
        response.raise_for_status()
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = getattr(response, "content", None)
    if body is None:
        text = getattr(response, "text", "")
        body = text.encode("utf-8") if isinstance(text, str) else text
    path.write_bytes(body)
    return path


def build_callback_checksum(uid: str, seed: str, content: str) -> str:
    return hashlib.sha256((uid + seed + content).encode("utf-8")).hexdigest()


def verify_callback_signature(uid: str, seed: str, content: str, checksum: str) -> bool:
    expected = build_callback_checksum(uid, seed, content)
    return hmac.compare_digest(expected, checksum)


def guess_content_type(path: str | os.PathLike[str]) -> str | None:
    return mimetypes.guess_type(str(path))[0]
