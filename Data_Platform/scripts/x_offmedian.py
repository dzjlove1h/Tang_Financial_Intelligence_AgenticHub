"""Read attributed posts from the static, serialized public OffMedian profile. Never run JS."""

import json
import re
from urllib.parse import urlsplit

from app.x_archive import valid_url

STREAM = re.compile(r"<script\b[^>]*\bdata-tsr-stream-part\b[^>]*>(.*?)</script>", re.S)
START = re.compile(r'\$R\[\d+\]=(\{id:"([0-9]{15,19})",authorHandle:"(\w{1,15})",)', re.ASCII)
TOKEN = re.compile(r'\s*(?:"(?:[^"\\]++|\\.)*"|\$R\[\d+\]=?|[\w.-]+|!0|!1|[{}:,\[\]])')
POST = re.compile(r"https://(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/([0-9]{15,19})/?")
EXPANDED = re.compile(
    r"https://(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/([0-9]{15,19})/(photo|video)/[0-9]+"
)


class _Literal:
    """Decode inert scalars, arrays and maps, including the page's shared array references."""

    def __init__(self, page: str, pos: int, refs: dict):
        self.page, self.pos, self.refs = page, pos, refs
        self.end = min(len(page), pos + 150_000)

    def token(self):
        token = TOKEN.match(self.page, self.pos, self.end)
        if not token:
            raise ValueError("x_index_format")
        self.pos = token.end()
        return token.group().strip()

    def value(self, token, depth=0):
        if depth > 24:
            raise ValueError("x_index_depth")
        if token.startswith("$R["):
            if not token.endswith("="):
                return self.refs.get(token)
            value = self.value(self.token(), depth + 1)
            self.refs[token[:-1]] = value
            return value
        if token.startswith('"'):
            return json.loads(token)
        if token not in ("[", "{"):
            # Unquoted flags, numbers and null cannot stand in for an original text or URL.
            return None
        obj = token == "{"
        result = {} if obj else []
        stop = "}" if obj else "]"
        item = self.token()
        while item != stop:
            if obj:
                if self.token() != ":":
                    raise ValueError("x_index_key")
                result[item.strip('"')] = self.value(self.token(), depth + 1)
            else:
                result.append(self.value(item, depth + 1))
            item = self.token()
            if item == ",":
                item = self.token()
            elif item != stop:
                raise ValueError("x_index_delimiter")
        return result


def _assets(handle, key, media):
    if not isinstance(media, list):
        raise ValueError("x_media_unknown")
    assets = []
    for slot, item in enumerate(media, 1):
        if not isinstance(item, dict):
            raise ValueError("x_media_unknown")
        expanded = item.get("expandedUrl") or ""
        link = EXPANDED.fullmatch(expanded)
        # Profiles also use the parent post ID and a one-based slot instead of an expanded link.
        if not link and (expanded or item.get("id") != f"{key}:{slot}"):
            raise ValueError("x_media_identity_mismatch")
        shared = link and (link[1].casefold() != handle.casefold() or link[2] != key)
        if shared and (
            item["type"] != "video" or link[2] == key or not 0 < int(link[2]) < int(key)
        ):
            raise ValueError("x_media_identity_mismatch")
        preview = item.get("previewUrl") or ""
        if not valid_url(preview, "image"):
            raise ValueError("x_invalid_preview")
        if (
            item["type"] == "photo"
            and (not link or link[3] == "photo")
            and urlsplit(preview).path.startswith("/media/")
        ):
            assets.append({"kind": "image", "url": preview})
        elif item["type"] in {"video", "animated_gif", "gif"} and (not link or link[3] == "video"):
            video = item.get("playbackUrl") or ""
            if not valid_url(video, "video") or not urlsplit(video).path.endswith(".mp4"):
                raise ValueError("x_missing_mp4")
            asset = {"kind": "video", "poster_url": preview, "variants": [video]}
            if shared or not link:
                # A main-post video can reference another original. Match both CDN IDs
                # and preserve that original's attribution. Never traverse quotedPost.media.
                movie = re.match(r"/(amplify_video|ext_tw_video)/(\d+)/", urlsplit(video).path)
                if not movie or not urlsplit(preview).path.startswith(
                    f"/{movie[1]}_thumb/{movie[2]}/"
                ):
                    raise ValueError("x_media_identity_mismatch")
                if shared:
                    if item.get("id") != movie[2]:
                        raise ValueError("x_media_identity_mismatch")
                    asset["attribution"] = f"https://x.com/{link[1]}/status/{link[2]}"
            assets.append(asset)
        else:
            raise ValueError("x_unsupported_media")
    return assets


def profile_posts(html: str, handle: str) -> dict:
    """Return candidates indexed by ID. Preserve invalid newest IDs so older posts cannot win."""
    posts = {}
    for script in STREAM.findall(html):
        if "$_TSR.router=" not in script:
            continue
        refs = {ref: [] for ref in re.findall(r"(\$R\[\d+\])=\[\]", script)}
        for match in START.finditer(script):
            key, author = match[2], match[3]
            if author.casefold() != handle.casefold():
                continue
            observation = {
                "post_id": key,
                "handle": author,
                "post_url": f"https://x.com/{author}/status/{key}",
            }
            try:
                reader = _Literal(script, match.start(1), refs)
                post = reader.value(reader.token())
                link = POST.fullmatch(post["url"])
                if (
                    not link
                    or link[1].casefold() != handle.casefold()
                    or link[2] != key
                    or post["id"] != key
                ):
                    raise ValueError("x_identity_mismatch")
                if post["authorHandle"].casefold() != handle.casefold() or post["format"] in {
                    "repost",
                    "retweet",
                }:
                    raise ValueError("x_unverified_author")
                media = _assets(handle, key, post["media"])
                if (
                    not isinstance(post["text"], str)
                    or not isinstance(post["publishedAt"], str)
                    or not post["publishedAt"]
                ):
                    raise ValueError("x_invalid_text")
                observation.update(
                    post_url=post["url"],
                    published_at=post["publishedAt"],
                    public_text=post["text"],
                    detail_text=post["text"],
                    page_author=author,
                    status="media_found" if media else "no_media_exposed",
                    assets=media,
                )
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                observation["error"] = (
                    str(exc) if re.fullmatch(r"x_\w+", str(exc)) else "x_index_format"
                )
            posts[key] = observation
    return posts


def _plain(text):
    return "".join(re.sub(r"https?://t\.co/\w+", "", text).split())


def matching_quote(html: str, observation: dict) -> dict | None:
    """Use a public citation only to corroborate an already discovered ID, author and text."""
    handle, key = observation["handle"], observation["post_id"]
    expected = _plain(observation.get("public_text", ""))
    if not expected:
        return None
    for script in STREAM.findall(html):
        if "$_TSR.router=" not in script or f"/status/{key}" not in script:
            continue
        for match in re.finditer(
            r'quotedPost:\$R\[\d+\]=(\{authorHandle:"(\w{1,15})",)', script, re.ASCII
        ):
            if match[2].casefold() != handle.casefold():
                continue
            try:
                reader = _Literal(script, match.start(1), {})
                quote = reader.value(reader.token())
                link = POST.fullmatch(quote["url"])
                if (
                    not link
                    or link[1].casefold() != handle.casefold()
                    or link[2] != key
                    or quote["authorHandle"].casefold() != handle.casefold()
                    or _plain(quote["text"]) != expected
                ):
                    continue
                media = _assets(handle, key, quote["media"])
                return {
                    **observation,
                    "page_author": handle,
                    "detail_text": quote["text"],
                    "status": "media_found" if media else "no_media_exposed",
                    "assets": media,
                }
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
    return None
