ARG API_BASE=codec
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

FROM runtime AS codec
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

FROM codec AS media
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

# Optional offline build on this workstation. Copy only the two static executables.
FROM runtime AS codec_local
COPY --from=tang-data-platform-media:020c-test /usr/local/lib/python3.12/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v7.0.2 /usr/local/bin/ffmpeg
COPY --from=tang-data-platform-media:020c-test /usr/local/bin/ffprobe /usr/local/bin/ffprobe

FROM ${API_BASE} AS api
COPY app/ app/
COPY scripts/x_direct.py scripts/x_public_io.py scripts/probe_xiaohongshu_http.py scripts/wechat_locator.py scripts/
COPY tools/WeixinMp-Python-Collector-Verify-Windows-x64/WeixinMp-Windows-x64/WeixinMpVerify.py tools/WeixinMp-Python-Collector-Verify-Windows-x64/WeixinMp-Windows-x64/
COPY database/migrations/ database/migrations/
USER 65534:65534
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
