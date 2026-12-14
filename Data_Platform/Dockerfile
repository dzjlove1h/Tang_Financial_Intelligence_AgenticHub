FROM python:3.12-slim-bookworm AS dependencies
WORKDIR /build
COPY requirements.txt .
RUN --mount=type=secret,id=platform_ca \
    if [ -s /run/secrets/platform_ca ]; then \
        cat /etc/ssl/certs/ca-certificates.crt /run/secrets/platform_ca >/tmp/platform-ca.pem; \
        export PIP_CERT=/tmp/platform-ca.pem; \
    fi \
    && pip install --no-cache-dir --prefix=/install -r requirements.txt \
    && rm -f /tmp/platform-ca.pem

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends espeak-ng flac \
    && rm -rf /var/lib/apt/lists/*
COPY --from=dependencies /install /usr/local

FROM runtime AS media
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-chi-sim \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir vosk==0.3.45 imageio-ffmpeg==0.6.0 \
    && python -c "import os,imageio_ffmpeg; os.symlink(imageio_ffmpeg.get_ffmpeg_exe(), '/usr/local/bin/ffmpeg')"
RUN --mount=type=secret,id=platform_ca \
    if [ -s /run/secrets/platform_ca ]; then \
        cat /etc/ssl/certs/ca-certificates.crt /run/secrets/platform_ca >/tmp/platform-ca.pem; \
        export PIP_CERT=/tmp/platform-ca.pem; \
    fi \
    && pip install --no-cache-dir funasr-onnx==0.4.12 \
    && rm -f /tmp/platform-ca.pem
COPY app/ app/
USER 65534:65534
CMD ["python","-m","app.media"]

FROM runtime AS api
COPY app/ app/
COPY scripts/x_direct.py scripts/x_public_io.py scripts/probe_xiaohongshu_http.py scripts/wechat_locator.py scripts/
COPY tools/WeixinMp-Python-Collector-Verify-Windows-x64/WeixinMp-Windows-x64/WeixinMpVerify.py tools/WeixinMp-Python-Collector-Verify-Windows-x64/WeixinMp-Windows-x64/
COPY database/migrations/ database/migrations/
USER 65534:65534
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
