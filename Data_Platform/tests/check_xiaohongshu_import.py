"""Verify browser export batches against the actual normalized import model."""

import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from app.import_adapters import ImportSource, NormalizedExport
from scripts.prepare_xiaohongshu_import import prepare


class ExportTests(unittest.TestCase):
    def test_paging_and_retry(self):
        source = ImportSource(uuid4(), "xiaohongshu", "johndotcom", None)
        posts = {}
        for i in range(101):
            key = f"{i:024x}"
            data = {
                "title": str(i),
                "body_text": "正文",
                "source_url": f"https://www.xiaohongshu.com/explore/{key}",
            }
            posts[key] = {"post_id": key, "observations": {"xiaohongshu": data}}
        report = {"platform": "xiaohongshu", "posts": posts}
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "pages"
            for _ in range(2):
                self.assertEqual(prepare(report, source.id, "test fixture", output), 101)
            pages = [
                NormalizedExport.model_validate(json.loads(file.read_text("utf-8")))
                for file in output.glob("*.json")
            ]
            self.assertEqual(sorted(len(page.documents) for page in pages), [1, 100])
            ids = [key for page in pages for key in page.resolve_account(source).list_ids()]
            self.assertEqual(set(ids), set(posts))
