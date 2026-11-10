import csv
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import ytscrapeqa as app


VIDEO_ID = "abcdefghijk"


def response(content, finish_reason="stop"):
    return SimpleNamespace(choices=[
        SimpleNamespace(
            finish_reason=finish_reason,
            message=SimpleNamespace(content=content),
        )
    ])


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def path(self, name, content=None):
        path = self.root / name
        if content is not None:
            path.write_text(content, encoding="utf-8")
        return path

    def read_csv(self, path):
        with path.open(encoding="utf-8", newline="") as file:
            return list(csv.DictReader(file))

    def test_video_urls_and_deduplication(self):
        urls = self.path("urls.txt", (
            f"# comments\nhttps://youtu.be/{VIDEO_ID}?t=1\n"
            f"https://www.youtube.com/shorts/{VIDEO_ID}\n"
            "https://www.youtube.com/watch?v=12345678901&list=PL123\n"
        ))
        self.assertEqual(len(app.read_urls(urls)), 2)
        for invalid in (
            f"https://youtube.com.evil.example/watch?v={VIDEO_ID}",
            "https://youtube.com/playlist?list=PL123",
            "file://youtube.com/watch?v=abcdefghijk",
            "https://youtu.be/too-short",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                app.video_id_from_url(invalid)

    def test_scrape_writes_metadata_and_replies(self):
        urls = self.path("urls.txt", f"https://youtube.com/shorts/{VIDEO_ID}\n")
        output = self.path("comments.csv")
        info = {
            "id": VIDEO_ID, "title": "Title", "channel": "Creator",
            "upload_date": "20260101",
            "comments": [
                {"id": "c1", "text": "first,\ncomment", "parent": "root",
                 "author": "A", "timestamp": 123, "like_count": 0},
                {"id": "c2", "text": "reply", "parent": "c1"},
            ],
        }
        youtube = Mock()
        youtube.extract_info.return_value = info
        youtube_class = Mock()
        youtube_class.return_value.__enter__ = Mock(return_value=youtube)
        youtube_class.return_value.__exit__ = Mock(return_value=False)
        with patch.object(app, "YoutubeDL", youtube_class):
            app.scrape(urls, output)
        self.assertTrue(youtube_class.call_args.args[0]["getcomments"])
        self.assertTrue(youtube_class.call_args.args[0]["skip_download"])
        rows = self.read_csv(output)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["comment_text"], "first,\ncomment")
        self.assertEqual(rows[0]["video_id"], VIDEO_ID)
        self.assertEqual(rows[0]["video_title"], "Title")
        self.assertEqual(rows[0]["like_count"], "0")
        self.assertEqual(rows[1]["parent_id"], "c1")

    def test_scrape_failure_preserves_existing_output(self):
        urls = self.path("urls.txt", f"https://youtu.be/{VIDEO_ID}\n")
        output = self.path("comments.csv", "previous")
        youtube_class = Mock()
        youtube_class.return_value.__enter__ = Mock(return_value=Mock(
            extract_info=Mock(return_value={"id": VIDEO_ID, "comments": None})
        ))
        youtube_class.return_value.__exit__ = Mock(return_value=False)
        with patch.object(app, "YoutubeDL", youtube_class), self.assertRaises(ValueError):
            app.scrape(urls, output)
        self.assertEqual(output.read_text(), "previous")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["comments.csv", "urls.txt"])

    def test_comment_limit_per_video_includes_replies(self):
        urls = self.path("urls.txt", "https://youtu.be/abcdefghijk\nhttps://youtu.be/12345678901\n")
        output = self.path("comments.csv")
        youtube = Mock()
        youtube.extract_info.side_effect = [
            {"id": video_id, "comments": [
                {"id": f"{video_id}-{i}", "text": str(i), "parent": "root" if i == 0 else "reply"}
                for i in range(4)
            ]}
            for video_id in ("abcdefghijk", "12345678901")
        ]
        youtube_class = Mock()
        youtube_class.return_value.__enter__ = Mock(return_value=youtube)
        youtube_class.return_value.__exit__ = Mock(return_value=False)
        with patch.object(app, "YoutubeDL", youtube_class):
            app.scrape(urls, output, max_comments=2)
        self.assertEqual(youtube_class.call_args.args[0]["extractor_args"], {
            "youtube": {"max_comments": ["2"]}
        })
        rows = self.read_csv(output)
        self.assertEqual(len(rows), 4)
        self.assertEqual([row["video_id"] for row in rows], [
            "abcdefghijk", "abcdefghijk", "12345678901", "12345678901",
        ])
        self.assertEqual([row["parent_id"] for row in rows], ["root", "reply", "root", "reply"])
        for invalid in (0, -1, True, 2.5):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                app.scrape(urls, output, max_comments=invalid)

    def test_analyze_preserves_rows_and_writes_all_booleans(self):
        comments = self.path("comments.csv", 'comment_id,comment_text\n1,"Great, thanks!"\n2,Why?\n')
        codes = self.path("codes.csv", "code,description\npositive,Positive sentiment\nquestion,Asks a question\n")
        output = self.path("coded.csv")
        client = Mock()
        client.chat.completions.create.side_effect = [
            response('{"positive":true,"question":false}'),
            response('{"positive":false,"question":true}'),
        ]
        with patch.object(app, "OpenAI", return_value=client) as factory:
            app.analyze(comments, codes, output, "model", "http://localhost:1234/v1")
        factory.assert_called_once_with(base_url="http://localhost:1234/v1")
        rows = self.read_csv(output)
        self.assertEqual([row["comment_id"] for row in rows], ["1", "2"])
        self.assertEqual([row["code:positive"] for row in rows], ["true", "false"])
        self.assertEqual([row["code:question"] for row in rows], ["false", "true"])
        request = client.chat.completions.create.call_args_list[0].kwargs
        self.assertEqual(request["response_format"], {"type": "json_object"})
        self.assertEqual(json.loads(request["messages"][1]["content"])["comment"], "Great, thanks!")

    def test_invalid_model_results_are_rejected(self):
        client = Mock()
        for content, finish in (
            ('{"a":true}', "stop"), ('{"a":true,"b":"false"}', "stop"),
            ('{"a":true,"b":false,"extra":false}', "stop"),
            ("not json", "stop"), ('{"a":true,"b":false}', "length"),
        ):
            with self.subTest(content=content, finish=finish):
                client.chat.completions.create.return_value = response(content, finish)
                with self.assertRaises(ValueError):
                    app.classify(client, "model", "text", {"a": "A", "b": "B"})

    def test_analysis_failure_is_atomic(self):
        comments = self.path("comments.csv", "comment_text\nfirst\nsecond\n")
        codes = self.path("codes.csv", "code,description\na,A\n")
        output = self.path("coded.csv", "old output")
        client = Mock()
        client.chat.completions.create.side_effect = [
            response('{"a":true}'), response('{"a":null}'),
        ]
        with patch.object(app, "OpenAI", return_value=client), self.assertRaisesRegex(ValueError, "comments.csv:3"):
            app.analyze(comments, codes, output, "model", None)
        self.assertEqual(output.read_text(), "old output")

    def test_invalid_codebook_and_output_collisions(self):
        for content in (
            "code,description\na,A\na,B\n",
            "code,description\n,A\n",
            "code,description\na,\n",
            "code,code,description\na,a,A\n",
        ):
            with self.subTest(content=content), self.assertRaises(ValueError):
                app.read_codebook(self.path("codes.csv", content))
        comments = self.path("comments.csv", "comment_text,code:a\nhello,true\n")
        codes = self.path("codes.csv", "code,description\na,A\n")
        with patch.object(app, "OpenAI"), self.assertRaises(ValueError):
            app.analyze(comments, codes, self.path("out.csv"), "model", None)
        with self.assertRaises(ValueError):
            app.ensure_distinct_output(comments, comments)


if __name__ == "__main__":
    unittest.main()
