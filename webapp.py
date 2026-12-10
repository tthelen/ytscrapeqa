"""Local web interface for the YouTube comment coding workflow."""

import csv
import hashlib
import io
import os
from pathlib import Path
import secrets
import threading
import traceback
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, render_template, request, send_file

import ytscrapeqa


ROOT = Path(__file__).resolve().parent
DEFAULT_BASE_URL = "https://litellm.uni-osnabrueck.de/v1"
DEFAULT_MODEL = "google/gemma-4-E4B-it"
DEFAULT_COMMENT_LIMIT = 200
FILES = {
    "videos": ("urls.txt", ["url"]),
    "codes": ("codes.csv", ["code", "description"]),
    "comments": ("comments.csv", ytscrapeqa.COMMENT_FIELDS),
    "results": ("coded_comments.csv", ytscrapeqa.COMMENT_FIELDS),
}
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"} | {
    h.strip() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()
}


class Cancelled(Exception):
    pass


def create_app(data_dir=None):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
    directory = Path(data_dir) if data_dir is not None else ROOT / "data"
    directory.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    lock = threading.RLock()
    job = {"state": "idle", "message": "No operation running."}

    def file_path(kind):
        if kind not in FILES:
            abort(404)
        return directory / FILES[kind][0]

    def revision(path):
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None

    def parse_content(kind, content):
        if kind == "videos":
            return ["url"], [[line] for line in content.splitlines()]
        reader = csv.reader(io.StringIO(content, newline=""), strict=True)
        try:
            headers = next(reader)
            rows = list(reader)
        except (StopIteration, csv.Error) as exc:
            raise ValueError(f"Invalid CSV: {exc}") from exc
        if not headers or any(not h.strip() for h in headers) or len(headers) != len(set(headers)):
            raise ValueError("CSV headers must be nonempty and unique.")
        if any(len(row) != len(headers) for row in rows):
            raise ValueError("Every CSV row must have the same number of columns as the header.")
        return headers, rows

    def load(kind):
        path = file_path(kind)
        if not path.exists():
            return {"headers": FILES[kind][1], "rows": [], "revision": None}
        headers, rows = parse_content(kind, path.read_text(encoding="utf-8-sig"))
        return {"headers": headers, "rows": rows, "revision": revision(path)}

    def save(kind, headers, rows, expected_revision):
        path = file_path(kind)
        if revision(path) != expected_revision:
            raise ValueError("The file changed on disk. Reload it before saving.")
        if not isinstance(headers, list) or not headers or any(
            not isinstance(h, str) or not h.strip() for h in headers
        ) or len(headers) != len(set(headers)):
            raise ValueError("Column names must be nonempty and unique.")
        if kind == "videos" and headers != ["url"]:
            raise ValueError("The video list must have one url column.")
        if not isinstance(rows, list) or any(
            not isinstance(row, list) or len(row) != len(headers)
            or any(not isinstance(value, str) for value in row)
            for row in rows
        ):
            raise ValueError("Invalid table rows.")
        if kind == "videos":
            if any("\n" in row[0] or "\r" in row[0] for row in rows):
                raise ValueError("Each video URL must occupy one line.")
            content = "".join(row[0] + "\n" for row in rows)
            # Use the same atomic replacement as the CSV workflow.
            import tempfile
            temp_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", newline="", dir=directory,
                    prefix=".urls.", suffix=".tmp", delete=False,
                ) as temp:
                    temp_path = Path(temp.name)
                    temp.write(content)
                os.replace(temp_path, path)
            finally:
                if temp_path and temp_path.exists():
                    temp_path.unlink()
        else:
            with ytscrapeqa.atomic_csv(path, headers) as writer:
                for row in rows:
                    writer.writerow(dict(zip(headers, row)))
        return load(kind)

    @app.before_request
    def protect_local_app():
        host = urlsplit("//" + request.host).hostname
        if host not in ALLOWED_HOSTS:
            abort(403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            if origin and urlsplit(origin).netloc != request.host:
                abort(403)
            if not secrets.compare_digest(request.headers.get("X-Local-Token", ""), token):
                abort(403)

    @app.errorhandler(ValueError)
    @app.errorhandler(csv.Error)
    def bad_request(error):
        return jsonify(error=str(error)), 400

    @app.get("/")
    def index():
        return render_template(
            "index.html", token=token, base_url=DEFAULT_BASE_URL, model=DEFAULT_MODEL,
            comment_limit=DEFAULT_COMMENT_LIMIT,
            has_env_key=bool(os.environ.get("OPENAI_API_KEY")),
        )

    @app.get("/api/files/<kind>")
    def get_file(kind):
        with lock:
            return jsonify(load(kind))

    @app.put("/api/files/<kind>")
    def put_file(kind):
        body = request.get_json()
        if not isinstance(body, dict):
            raise ValueError("Expected a JSON object.")
        with lock:
            if job["state"] in ("running", "cancelling"):
                return jsonify(error="Wait for the current operation to finish before saving."), 409
            return jsonify(save(kind, body.get("headers"), body.get("rows"), body.get("revision")))

    @app.post("/api/files/<kind>/import")
    def import_file(kind):
        body = request.get_json()
        if not isinstance(body, dict) or not isinstance(body.get("content"), str):
            raise ValueError("Expected file content.")
        file_path(kind)
        headers, rows = parse_content(kind, body["content"].lstrip("\ufeff"))
        with lock:
            if job["state"] in ("running", "cancelling"):
                return jsonify(error="Wait for the current operation to finish before importing."), 409
            return jsonify(save(kind, headers, rows, body.get("revision")))

    @app.get("/api/files/<kind>/download")
    def download(kind):
        with lock:
            path = file_path(kind)
            if not path.is_file():
                abort(404)
            return send_file(path, as_attachment=True, download_name=path.name, conditional=False)

    def progress(message):
        with lock:
            if job["state"] == "cancelling":
                raise Cancelled("Cancelled; the previous output was not changed.")
            job["message"] = message

    def run_job(operation, settings):
        try:
            if operation == "scrape":
                ytscrapeqa.scrape(
                    file_path("videos"), file_path("comments"), progress=progress,
                    max_comments=settings["max_comments"],
                )
            else:
                ytscrapeqa.analyze(
                    file_path("comments"), file_path("codes"), file_path("results"),
                    settings["model"], settings["base_url"],
                    api_key=settings.get("api_key") or None, progress=progress,
                )
        except Cancelled as exc:
            with lock:
                job.update(state="cancelled", message=str(exc))
        except Exception as exc:
            traceback.print_exc()
            with lock:
                job.update(state="failed", message=str(exc) or type(exc).__name__)
        else:
            with lock:
                job.update(state="completed", message="Operation completed.")

    @app.get("/api/job")
    def job_status():
        with lock:
            return jsonify(job.copy())

    @app.post("/api/job")
    def start_job():
        body = request.get_json()
        if not isinstance(body, dict) or body.get("operation") not in ("scrape", "analyze"):
            raise ValueError("Choose scrape or analyze.")
        operation = body["operation"]
        settings = {}
        if operation == "scrape":
            limit = body.get("max_comments", DEFAULT_COMMENT_LIMIT)
            if type(limit) is not int or limit < 1:
                raise ValueError("Comment limit must be a positive integer.")
            settings["max_comments"] = limit
        else:
            for name in ("model", "base_url"):
                if not isinstance(body.get(name), str) or not body[name].strip():
                    raise ValueError(f"{name} is required.")
                settings[name] = body[name].strip()
            parsed_url = urlsplit(settings["base_url"])
            if parsed_url.scheme not in ("http", "https") or not parsed_url.hostname or parsed_url.username:
                raise ValueError("Base URL must be an HTTP(S) URL without credentials.")
            if not isinstance(body.get("api_key", ""), str):
                raise ValueError("API key must be text.")
            settings["api_key"] = body.get("api_key", "")
        with lock:
            if job["state"] in ("running", "cancelling"):
                return jsonify(error="An operation is already running."), 409
            required = ("videos",) if operation == "scrape" else ("comments", "codes")
            if any(not file_path(kind).is_file() for kind in required):
                raise ValueError("Save the required input files before starting.")
            job.clear()
            job.update(state="running", operation=operation, message="Starting...")
            worker = threading.Thread(target=run_job, args=(operation, settings), daemon=True)
            worker.start()
            return jsonify(job.copy()), 202

    @app.post("/api/job/cancel")
    def cancel_job():
        with lock:
            if job["state"] != "running":
                return jsonify(error="No operation is running."), 409
            job.update(state="cancelling", message="Cancelling after the current request finishes...")
            return jsonify(job.copy())

    return app


if __name__ == "__main__":
    create_app(os.environ.get("DATA_DIR")).run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5555")),
        debug=False, threaded=True,
    )