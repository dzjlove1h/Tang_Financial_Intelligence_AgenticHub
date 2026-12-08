"""Download X media temporarily and verify the bytes stored in RustFS."""

import hashlib
import re
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from boto3.exceptions import S3UploadFailedError
from botocore.exceptions import BotoCoreError, ClientError

from . import object_store

ARCHIVE_BUCKET = "tang-x-media-local"
CHUNK = 1024 * 1024
HOSTS = {"image": {"pbs.twimg.com"}, "video": {"video.twimg.com", "video-s.twimg.com"}}


def valid_url(url, kind):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc in HOSTS[kind] and not parts.fragment


class CDNRedirect(HTTPRedirectHandler):
    def __init__(self, kind):
        self.kind = kind

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not valid_url(newurl, self.kind):
            raise ValueError("Unexpected media redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_media(response, target, kind):
    """Spool one whole file and reject partial, HTML or mismatched responses."""
    if response.status != 200 or response.headers.get("Content-Range"):
        raise ValueError("Incomplete media response")
    digest = hashlib.sha256()
    size = 0
    while block := response.read(CHUNK):
        target.write(block)
        digest.update(block)
        size += len(block)
    length = response.headers.get("Content-Length")
    if not size or (length is not None and int(length) != size):
        raise ValueError("Incomplete media body")
    target.seek(0)
    head = target.read(16)
    target.seek(0)
    return size, media_type(head, kind), digest.hexdigest()


def media_type(head, kind):
    if head.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif head.startswith((b"GIF87a", b"GIF89a")):
        mime = "image/gif"
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        mime = "image/webp"
    elif head[4:8] == b"ftyp":
        mime = "video/mp4"
    else:
        raise ValueError("Unsupported media signature")
    if not mime.startswith(kind + "/"):
        raise ValueError("Media kind mismatch")
    return mime


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def archive_file(folder, job, store_error=None):
    kind, url = job["kind"], job["url"]
    if not valid_url(url, kind):
        raise ValueError("No supported public CDN file URL")
    # Only verified handles and numeric post IDs are accepted by the batch reader.
    if not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", job["handle"]) or not re.fullmatch(
        r"[0-9]{1,20}", job["post_id"]
    ):
        raise ValueError("Invalid post identity")
    role = job["role"]
    if (role, kind) not in {("image", "image"), ("video", "video"), ("poster", "image")}:
        raise ValueError("Invalid asset role")
    tag = hashlib.sha256(url.encode()).hexdigest()[:24]
    ext = Path(urlsplit(url).path).suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4"}:
        ext = ".mp4" if kind == "video" else ".img"
    key = f"{job['handle'].lower()}/{job['post_id']}/{role}-{tag}{ext}"
    path = folder / "files" / key
    path.parent.mkdir(parents=True, exist_ok=True)
    s3 = None if store_error else object_store.client()
    remote = None
    try:
        if s3 is not None:
            remote = s3.head_object(Bucket=ARCHIVE_BUCKET, Key=key)
    except ClientError as e:
        if e.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            store_error = str(e)
    except BotoCoreError as e:
        store_error = str(e)
    checksum = remote["Metadata"].get("sha256") if remote else None
    receipt = path.with_suffix(path.suffix + ".sha256")
    if not path.is_file() and checksum and not store_error:
        try:
            if object_hash(s3, key) == checksum:
                receipt.unlink(missing_ok=True)
                return {
                    "bytes": remote["ContentLength"],
                    "sha256": checksum,
                    "object_key": key,
                    "status": "ready",
                }
        except (BotoCoreError, ClientError, OSError, ValueError) as error:
            return {"status": "failed", "reason": str(error)}
    local_hash = file_hash(path) if path.is_file() else None
    known = receipt.read_text().strip() if receipt.exists() else ""
    expected = known if re.fullmatch(r"[a-f0-9]{64}", known) else checksum
    if local_hash is None or local_hash != expected:
        scratch = None
        try:
            with NamedTemporaryFile(dir=path.parent, prefix=".part-", delete=False) as temp:
                scratch = Path(temp.name)
                if checksum and checksum == expected:
                    s3.download_fileobj(ARCHIVE_BUCKET, key, temp)
                else:
                    request = Request(url, headers={"User-Agent": "TangDataPlatform/1.0"})
                    with build_opener(CDNRedirect(kind)).open(request, timeout=60) as response:
                        _, _, local_hash = read_media(response, temp, kind)
            if checksum and checksum == expected:
                local_hash = file_hash(scratch)
                if local_hash != checksum:
                    raise ValueError("RustFS download checksum mismatch")
            scratch.replace(path)
            receipt.write_text(local_hash, encoding="ascii")
        finally:
            if scratch is not None:
                scratch.unlink(missing_ok=True)
    record = {"file": "files/" + key, "bytes": path.stat().st_size, "sha256": local_hash}
    if store_error:
        return {**record, "status": "local_only", "reason": store_error}
    try:
        verify_object(s3, key, path, kind, local_hash, remote)
    except (BotoCoreError, ClientError, S3UploadFailedError, OSError, ValueError) as error:
        return {**record, "status": "local_only", "reason": str(error)}
    path.unlink()
    receipt.unlink(missing_ok=True)
    return {"bytes": record["bytes"], "sha256": local_hash, "object_key": key, "status": "ready"}


def verify_object(s3, key, path, kind, local_hash, remote):
    if (
        remote
        and remote["Metadata"].get("sha256") == local_hash
        and path.stat().st_size == remote["ContentLength"]
        and object_hash(s3, key) == local_hash
    ):
        return
    with path.open("rb") as f:
        mime = media_type(f.read(16), kind)
    s3.upload_file(
        str(path),
        ARCHIVE_BUCKET,
        key,
        ExtraArgs={"ContentType": mime, "Metadata": {"sha256": local_hash}},
    )
    if object_hash(s3, key) != local_hash:
        raise ValueError("RustFS read-back checksum mismatch")


def object_hash(s3, key):
    with closing(s3.get_object(Bucket=ARCHIVE_BUCKET, Key=key)["Body"]) as body:
        check = hashlib.sha256()
        for block in body.iter_chunks(chunk_size=CHUNK):
            check.update(block)
    return check.hexdigest()
