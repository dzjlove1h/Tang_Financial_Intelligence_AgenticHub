"""Validate, stage and verify public media files in an isolated RustFS bucket."""

import hashlib
import re
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from boto3.exceptions import S3UploadFailedError
from botocore.exceptions import BotoCoreError, ClientError

from . import object_store

CHUNK = 1024 * 1024


class CDNRedirect(HTTPRedirectHandler):
    def __init__(self, kind, validate):
        self.kind = kind
        self.validate = validate

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.validate(newurl, self.kind):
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


def media_key(prefix: str, role: str, kind: str, url: str) -> str:
    """Return the stable object key for one public attachment."""
    tag = hashlib.sha256(url.encode()).hexdigest()[:24]
    ext = Path(urlsplit(url).path).suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4"}:
        ext = ".mp4" if kind == "video" else ".img"
    return f"{prefix}/{role}-{tag}{ext}"


def archive_asset(
    folder: Path,
    job: dict,
    prefix: str,
    bucket: str,
    validate: Callable[[str, str], bool],
    store_error: str | None = None,
    *,
    expected_sha256: str | None = None,
) -> dict:
    """Return the file receipt; invalid media raises ValueError and transfer errors may propagate."""
    kind, url, role = job["kind"], job["url"], job["role"]
    if (role, kind) not in {
        ("image", "image"),
        ("cover", "image"),
        ("poster", "image"),
        ("video", "video"),
    }:
        raise ValueError("Invalid media role")
    if not validate(url, kind):
        raise ValueError("Unsupported media URL")
    key = media_key(prefix, role, kind, url)
    path = folder / "files" / key
    path.parent.mkdir(parents=True, exist_ok=True)
    s3 = None if store_error else object_store.client()
    remote = None
    try:
        if s3 is not None:
            remote = s3.head_object(Bucket=bucket, Key=key)
    except ClientError as e:
        if e.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            store_error = str(e)
    except BotoCoreError as e:
        store_error = str(e)
    checksum = remote["Metadata"].get("sha256") if remote else None
    if expected_sha256 and remote and checksum != expected_sha256:
        raise ValueError("archived_media_digest_changed")
    receipt = path.with_suffix(path.suffix + ".sha256")
    if not path.is_file() and checksum and not store_error:
        try:
            if object_hash(s3, key, bucket) == checksum:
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
                    s3.download_fileobj(bucket, key, temp)
                else:
                    request = Request(url, headers={"User-Agent": "TangDataPlatform/1.0"})
                    with build_opener(CDNRedirect(kind, validate)).open(
                        request, timeout=60
                    ) as response:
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
    if expected_sha256 and local_hash != expected_sha256:
        # A disappeared file may be restored from its original CDN only if every
        # byte matches. A replacement at the same URL must not rewrite an edition.
        raise ValueError("archived_media_digest_changed")
    record = {"file": "files/" + key, "bytes": path.stat().st_size, "sha256": local_hash}
    if store_error:
        return {**record, "status": "local_only", "reason": store_error}
    try:
        verify_object(s3, key, path, kind, local_hash, remote, bucket)
    except (BotoCoreError, ClientError, S3UploadFailedError, OSError, ValueError) as error:
        return {**record, "status": "local_only", "reason": str(error)}
    path.unlink()
    receipt.unlink(missing_ok=True)
    return {"bytes": record["bytes"], "sha256": local_hash, "object_key": key, "status": "ready"}


def verify_object(s3, key, path, kind, local_hash, remote, bucket):
    if (
        remote
        and remote["Metadata"].get("sha256") == local_hash
        and path.stat().st_size == remote["ContentLength"]
        and object_hash(s3, key, bucket) == local_hash
    ):
        return
    with path.open("rb") as f:
        mime = media_type(f.read(16), kind)
    s3.upload_file(
        str(path),
        bucket,
        key,
        ExtraArgs={"ContentType": mime, "Metadata": {"sha256": local_hash}},
    )
    if object_hash(s3, key, bucket) != local_hash:
        raise ValueError("RustFS read-back checksum mismatch")


def object_hash(s3, key, bucket):
    with closing(s3.get_object(Bucket=bucket, Key=key)["Body"]) as body:
        check = hashlib.sha256()
        for block in body.iter_chunks(chunk_size=CHUNK):
            check.update(block)
    return check.hexdigest()
