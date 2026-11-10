import csv
import io
from pathlib import Path
import re
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import webapp


class WebAppTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.app = webapp.create_app(self.path)
        self.app.testing = True
        self.client = self.app.test_client()
        html = self.client.get("/").get_data(as_text=True)
        self.token = re.search(r'name="local-token" content="([^"]+)"', html).group(1)
        self.headers = {"X-Local-Token": self.token}

    def get_file(self, kind):
        return self.client.get(f"/api/files/{kind}").get_json()

    def save(self, kind, headers, rows, revision=None):
        return self.client.put(
            f"/api/files/{kind}", headers=self.headers,
            json={"headers": headers, "rows": rows, "revision": revision},
        )

    def wait_for(self, *states):
        for _ in range(200):
            job = self.client.get("/api/job").get_json()
            if job["state"] in states:
                return job
            time.sleep(0.01)
        self.fail(f"Job did not reach {states}")

    def test_defaults_and_local_protection(self):
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn(webapp.DEFAULT_MODEL, page)
        self.assertIn(webapp.DEFAULT_BASE_URL, page)
        self.assertIn('href="https://keyosk.uni-osnabrueck.de/"', page)
        self.assertNotIn('id="add-column"', page)
        self.assertEqual(self.client.get("/", headers={"Host": "attacker.example"}).status_code, 403)
        self.assertEqual(self.client.put("/api/files/codes", json={}).status_code, 403)
        self.assertEqual(
            self.client.put("/api/files/codes", json={}, headers={
                **self.headers, "Origin": "https://evil.example"
            }).status_code, 403,
        )

    def test_create_edit_import_download_and_stale_write(self):
        self.assertIsNone(self.get_file("codes")["revision"])
        result = self.save("codes", ["code", "description"], [["a", "One,\ntwo"]])
        self.assertEqual(result.status_code, 200)
        version = result.get_json()["revision"]
        self.assertEqual(self.get_file("codes")["rows"], [["a", "One,\ntwo"]])
        self.assertEqual(
            self.save("codes", ["code", "description"], [["b", "B"]]).status_code, 400,
        )
        imported = self.client.post("/api/files/codes/import", headers=self.headers, json={
            "content": "\ufeffcode,description\nb,B\n", "revision": version,
        })
        self.assertEqual(imported.get_json()["rows"], [["b", "B"]])
        downloaded = self.client.get("/api/files/codes/download")
        self.assertEqual(list(csv.reader(io.StringIO(downloaded.get_data(as_text=True)))), [
            ["code", "description"], ["b", "B"],
        ])
        downloaded.close()
        self.assertEqual(self.client.get("/api/files/unknown").status_code, 404)
        bad = self.client.post("/api/files/codes/import", headers=self.headers, json={
            "content": "code,description\nbroken\n", "revision": imported.get_json()["revision"],
        })
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.get_file("codes")["rows"], [["b", "B"]])

    def test_video_files_round_trip_and_validation(self):
        result = self.save("videos", ["url"], [["https://youtu.be/abcdefghijk"], ["# note"], [""]])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.get_file("videos")["rows"], [["https://youtu.be/abcdefghijk"], ["# note"], [""]])
        self.assertEqual(
            self.save("videos", ["url"], [["two\nlines"]], result.get_json()["revision"]).status_code, 400,
        )

    def test_run_scrape_blocks_writes_and_allows_cancellation(self):
        self.save("videos", ["url"], [["https://youtu.be/abcdefghijk"]])
        started = threading.Event()
        release = threading.Event()
        def fake_scrape(urls, output, progress, max_comments):
            self.assertEqual(max_comments, 200)
            started.set()
            release.wait(5)
            progress("finished request")
        with patch.object(webapp.ytscrapeqa, "scrape", side_effect=fake_scrape):
            response = self.client.post("/api/job", headers=self.headers, json={"operation": "scrape"})
            self.assertEqual(response.status_code, 202)
            self.assertTrue(started.wait(2))
            self.assertEqual(self.save("codes", ["code"], []).status_code, 409)
            self.assertEqual(self.client.post("/api/job", headers=self.headers, json={"operation": "scrape"}).status_code, 409)
            self.assertEqual(self.client.post("/api/job/cancel", headers=self.headers).status_code, 200)
            release.set()
            job = self.wait_for("cancelled")
            self.assertIn("previous output was not changed", job["message"])

    def test_scrape_limit_validation_and_forwarding(self):
        self.save("videos", ["url"], [["https://youtu.be/abcdefghijk"]])
        for value in (0, -1, 1.5, True, "20", None):
            with self.subTest(value=value):
                result = self.client.post("/api/job", headers=self.headers, json={
                    "operation": "scrape", "max_comments": value,
                })
                self.assertEqual(result.status_code, 400)
        with patch.object(webapp.ytscrapeqa, "scrape") as scrape:
            response = self.client.post("/api/job", headers=self.headers, json={
                "operation": "scrape", "max_comments": 17,
            })
            self.assertEqual(response.status_code, 202)
            self.wait_for("completed")
            self.assertEqual(scrape.call_args.kwargs["max_comments"], 17)

    def test_analyze_uses_settings_and_records_errors(self):
        self.save("comments", ["comment_text"], [["hello"]])
        self.save("codes", ["code", "description"], [["a", "A"]])
        with patch.object(webapp.ytscrapeqa, "analyze") as analyze:
            response = self.client.post("/api/job", headers=self.headers, json={
                "operation": "analyze", "model": "my-model", "base_url": "https://example.com/v1",
                "api_key": "temporary-key",
            })
            self.assertEqual(response.status_code, 202)
            self.wait_for("completed")
            self.assertEqual(analyze.call_args.args[3:5], ("my-model", "https://example.com/v1"))
            self.assertEqual(analyze.call_args.kwargs["api_key"], "temporary-key")
            self.assertNotIn("temporary-key", str(self.client.get("/api/job").get_json()))
        with patch.object(webapp.ytscrapeqa, "analyze", side_effect=ValueError("broken model output")):
            self.client.post("/api/job", headers=self.headers, json={
                "operation": "analyze", "model": "m", "base_url": "https://example.com/v1",
            })
            self.assertEqual(self.wait_for("failed")["message"], "broken model output")
        self.assertEqual(self.client.post("/api/job", headers=self.headers, json={
            "operation": "analyze", "model": "m", "base_url": "file:///etc/passwd",
        }).status_code, 400)

    def test_complete_workflow_creates_coded_csv(self):
        self.save("videos", ["url"], [["https://youtube.com/shorts/abcdefghijk"]])
        self.save("codes", ["code", "description"], [["positive", "Positive sentiment"]])
        youtube = MagicMock()
        youtube.__enter__.return_value.extract_info.return_value = {
            "id": "abcdefghijk", "title": "Video", "comments": [
                {"id": "one", "text": "Great!", "parent": "root"},
            ],
        }
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content='{"positive":true}'))
        ])
        with patch.object(webapp.ytscrapeqa, "YoutubeDL", return_value=youtube), \
             patch.object(webapp.ytscrapeqa, "OpenAI", return_value=client):
            self.assertEqual(self.client.post(
                "/api/job", headers=self.headers, json={"operation": "scrape"},
            ).status_code, 202)
            self.wait_for("completed")
            self.assertEqual(self.client.post("/api/job", headers=self.headers, json={
                "operation": "analyze", "model": "model", "base_url": "https://example.com/v1",
                "api_key": "test-key",
            }).status_code, 202)
            self.wait_for("completed")
        with (self.path / "coded_comments.csv").open(newline="", encoding="utf-8") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["comment_text"], "Great!")
        self.assertEqual(rows[0]["comment_id"], "one")
        self.assertEqual(rows[0]["code:positive"], "true")


if __name__ == "__main__":
    unittest.main()
