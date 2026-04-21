#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from mineru_client import MinerUClient


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Easy MinerU runner for local files and URLs')
    parser.add_argument('--token', default=os.getenv('MINERU_TOKEN'), help='MinerU token for precision API; can also come from MINERU_TOKEN')
    parser.add_argument('--mode', choices=['precision-local', 'precision-local-bundle', 'precision-directory-bundles', 'precision-url', 'agent-local', 'agent-url'], required=True)
    parser.add_argument('--input', required=True, help='Local file path or remote URL depending on mode')
    parser.add_argument('--language', default='ch')
    parser.add_argument('--page-range')
    parser.add_argument('--poll-interval', type=float, default=3.0)
    parser.add_argument('--timeout', type=float, default=300.0)
    parser.add_argument('--request-timeout', type=float, default=60.0)
    parser.add_argument('--bundle-output-dir', help='When using precision-local-bundle or precision-directory-bundles, where to download and extract result zip files')
    parser.add_argument('--non-recursive', action='store_true', help='When using precision-directory-bundles, scan only the top directory')
    parser.add_argument('--download-markdown', action='store_true', help='When using agent API, download markdown text into the JSON output')
    parser.add_argument('--extra-format', action='append', default=[], help='Extra precision export format: docx/html/latex; can be repeated')
    return parser


def main() -> None:
    args = build_parser().parse_args()
    client = MinerUClient(
        token=args.token,
        poll_interval=args.poll_interval,
        timeout=args.timeout,
        request_timeout=args.request_timeout,
    )

    if args.mode == 'precision-local':
        result = client.precision_parse_local_files([Path(args.input)], page_ranges=args.page_range, extra_formats=args.extra_format)
        payload = result[0].raw
    elif args.mode == 'precision-local-bundle':
        output_dir = Path(args.bundle_output_dir or './mineru_output')
        bundle = client.precision_parse_local_bundle(
            Path(args.input),
            output_dir=output_dir,
            page_ranges=args.page_range,
            extra_formats=args.extra_format,
        )
        payload = {
            'task': bundle.task.raw,
            'zip_path': str(bundle.zip_path),
            'extract_dir': str(bundle.extract_dir),
            'markdown_path': str(bundle.markdown_path) if bundle.markdown_path else None,
            'html_path': str(bundle.html_path) if bundle.html_path else None,
            'layout_path': str(bundle.layout_path) if bundle.layout_path else None,
            'content_list_path': str(bundle.content_list_path) if bundle.content_list_path else None,
            'model_path': str(bundle.model_path) if bundle.model_path else None,
        }
    elif args.mode == 'precision-directory-bundles':
        output_dir = Path(args.bundle_output_dir or './mineru_output')
        bundles = client.precision_parse_local_directory_bundles(
            Path(args.input),
            output_dir=output_dir,
            recursive=not args.non_recursive,
            page_ranges=args.page_range,
            extra_formats=args.extra_format,
        )
        payload = [
            {
                'task': bundle.task.raw,
                'zip_path': str(bundle.zip_path),
                'extract_dir': str(bundle.extract_dir),
                'markdown_path': str(bundle.markdown_path) if bundle.markdown_path else None,
                'html_path': str(bundle.html_path) if bundle.html_path else None,
                'layout_path': str(bundle.layout_path) if bundle.layout_path else None,
                'content_list_path': str(bundle.content_list_path) if bundle.content_list_path else None,
                'model_path': str(bundle.model_path) if bundle.model_path else None,
            }
            for bundle in bundles
        ]
    elif args.mode == 'precision-url':
        result = client.precision_parse_url(args.input, page_ranges=args.page_range, extra_formats=args.extra_format)
        payload = result.raw
    elif args.mode == 'agent-local':
        result = client.agent_parse_local_file(args.input, page_range=args.page_range, language=args.language, download_markdown=args.download_markdown)
        payload = result.raw | {'markdown_text': result.markdown_text}
    else:
        result = client.agent_parse_url(args.input, page_range=args.page_range, language=args.language, download_markdown=args.download_markdown)
        payload = result.raw | {'markdown_text': result.markdown_text}

    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
