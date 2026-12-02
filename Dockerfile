FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 HF_HUB_DISABLE_XET=1
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home vadarod && mkdir /app/var && chown vadarod /app /app/var
COPY requirements.txt requirements-voice.txt requirements-ocr.txt ./
RUN pip install -r requirements.txt -r requirements-voice.txt -r requirements-ocr.txt

COPY --chown=10001:10001 *.py ./
COPY --chown=10001:10001 static/ ./static/
USER 10001:10001
RUN python voice.py && python document_ocr.py
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
