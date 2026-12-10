# YouTube comment qualitative coding

Collect comments (including replies when available) from YouTube videos and Shorts,
then classify each comment against a CSV codebook using an OpenAI-compatible chat
completion API. No video files are downloaded.

## Setup

Requires Python 3.11 or newer. In a virtual environment, install dependencies:

```sh
python -m pip install -r requirements.txt
```

## Local web app

Start the app from this directory:

```sh
python webapp.py
```

Open <http://127.0.0.1:5000>. The browser loads Bootstrap CSS from a CDN, so an
internet connection is needed for styling; the app itself uses plain JavaScript
and requires no frontend build. The server listens only on the local machine and
has no user accounts; do not expose it on a network or use it for untrusted users.

The four tabs create, edit, filter, import and download the workspace files.
Add or remove rows and save the table before running a step. Imports replace the
selected saved file; video imports are text files with one URL per line, and the
other imports are CSVs with headers. The tables are paginated and filtering does
not remove rows. In coded results, add multiple filters to show rows matching
all conditions; each filter searches a chosen column or all columns, ignoring case.
Filters affect only the view, not the saved or downloaded file. Files are stored in the project's `data/` directory as
`urls.txt`, `codes.csv`, `comments.csv`, and `coded_comments.csv`, and may also
be edited outside the app. A stale table cannot overwrite changes made on disk;
reload it first.

Use **Scrape comments** and **Analyze comments** to run the workflow. Scrapes
collect at most the specified number of comments per video, including replies;
the default is 200. YouTube may return fewer. Successful steps replace their
output file, so download it first if you need to keep an
earlier version. The status panel reports progress and errors. Only one operation
can run at a time; cancellation is cooperative and waits for the current video
extraction or model request to finish. If cancellation arrives after the final
save has begun, the operation may complete instead. A cancelled operation does not save
partial output. Closing the browser does not stop a running operation, but stopping
the server does. The GUI defaults to
`https://litellm.uni-osnabrueck.de/v1` and `google/gemma-4-E4B-it`; both can be
changed. Enter the API key in the form or set `OPENAI_API_KEY` before starting
the app. Get a key from <https://keyosk.uni-osnabrueck.de/>. Form keys are held
only in memory and are not written to the workspace.

## Command line

Create `urls.txt` with one video URL per line. Blank lines and lines beginning
with `#` are ignored; repeated video IDs are only scraped once.

```text
https://www.youtube.com/watch?v=VIDEO_ID
https://www.youtube.com/shorts/VIDEO_ID
```

Create a UTF-8 `codes.csv` with `code` and `description` columns. Code names
must be unique and both values must be nonempty. Use CSV quoting for commas.

```csv
code,description
positive,Expresses a positive opinion of the video.
question,Asks a question.
```

```sh
python ytscrapeqa.py scrape --urls urls.txt --output comments.csv
export OPENAI_API_KEY="your-api-key"
python ytscrapeqa.py analyze --comments comments.csv --codes codes.csv \
  --output coded_comments.csv --model YOUR_MODEL
```

For the command line, optionally add `--max-comments 200` to limit the number
of comments (including replies) per video. Without it, scraping is unlimited.

For another OpenAI-compatible provider, pass `--base-url
https://your-provider.example/v1` or set `OPENAI_BASE_URL`. Set
`OPENAI_API_KEY` as required by the provider; for a local server that does not
require authentication the OpenAI client still requires a nonempty placeholder
key. The provider must support chat completions with `response_format` set to
`json_object`. Each comment is sent in a separate request, along with the entire
codebook. Check your provider's privacy policy, context limits, rate limits and
costs before running; the comments are sent to that provider.

`comments.csv` contains the video ID, canonical video URL, title, channel and
upload date, plus comment ID, parent ID, text, author information, Unix timestamp,
like count and other metadata returned by yt-dlp. Missing metadata is blank.
Top-level comments may have `root` as the parent ID. YouTube may restrict or
disable comments, and yt-dlp can only retrieve what YouTube makes available;
an empty list does not prove that no comments exist. If yt-dlp reports comments
as unavailable rather than an empty list, scraping stops with an error.

`coded_comments.csv` retains the input columns and adds one column per code,
named `code:<code>`, with `true` or `false`. Existing columns with those names
are rejected. Model results are estimates, not ground truth, and should be
reviewed by a researcher. Invalid, incomplete, or non-boolean model responses
abort the run rather than being treated as negative classifications.

Both commands replace their output only after the entire run succeeds; errors
leave any previous output untouched. They do not resume partial runs. Scraping
may require a current yt-dlp version. This tool does not configure YouTube
authentication, so videos that require it may not be accessible.
Use and retain data in accordance with applicable YouTube terms, privacy
requirements, and research ethics.

## Docker deployment

Build the image from this directory:

```sh
docker build -t ytscrapeqa .
```

Alternatively pull the pre-built public image via:

```sh
docker pull ghcr.io/bkuepker/ytscrapeqa:latest
```

Then run it via this command:

```sh
docker run -d --name ytscrapeqa \
  -p HOST_IP:HOST_PORT:5555 \
  -v HOST_PATH:/data \
  -e ALLOWED_HOSTS=HOST_IP \
  -e OPENAI_API_KEY=YOUR_API_KEY
  --restart unless-stopped \
  ytscrapeqa
```

Replace HOST_IP, HOST_PORT and HOST_PATH with the respective values for your host machine. Optionally set YOUR_API_KEY or remove the env variable and enter it in the WebUI.

### Data directory permissions

The container runs as a non-root user. The host folder must be writable by it:

```bash
mkdir -p HOST_PATH
chown 1000:1000 HOST_PATH
```

Alternatively, run the container with `--user $(id -u):$(id -g)`.

### Security

The app has **no authentication**. Don't expose it to the internet. Keep it on your LAN or behind a VPN.