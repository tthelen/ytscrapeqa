FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    DATA_DIR=/data

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY webapp.py ytscrapeqa.py ./
COPY static static
COPY templates templates

RUN useradd -m app && mkdir /data && chown app /data
USER app

VOLUME /data
EXPOSE 5555

CMD ["python", "webapp.py"]