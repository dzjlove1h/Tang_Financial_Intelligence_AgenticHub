"""Check public WeChat article links and report whether the text was readable."""

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

PUBLIC_LINK_KEYS = {"__biz", "mid", "idx", "sn"}


def public_article_url(value):
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if url.scheme != "https" or url.netloc != "mp.weixin.qq.com":
        return None
    if re.fullmatch(r"/s/[A-Za-z0-9_-]+", url.path):
        return urlunsplit((url.scheme, url.netloc, url.path, "", ""))
    if url.path not in ("/s", "/s/index.html"):
        return None
    pairs = [(key, item) for key, item in parse_qsl(url.query) if key in PUBLIC_LINK_KEYS]
    if len(pairs) == 4 and {key for key, _ in pairs} == PUBLIC_LINK_KEYS:
        return urlunsplit((url.scheme, url.netloc, "/s", urlencode(pairs), ""))
    return None


class ArticleBody(HTMLParser):
    blocks = {"blockquote", "br", "div", "h1", "h2", "h3", "h4", "li", "p", "section", "tr"}
    hidden_tags = {"noscript", "script", "style", "template"}

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.finished = False
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if self.finished:
            return
        if not self.depth:
            if tag == "div" and dict(attrs).get("id") == "js_content":
                self.depth = 1
            return

        if tag == "div":
            self.depth += 1
        if tag in self.hidden_tags:
            self.hidden += 1
        if not self.hidden and tag in self.blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag in self.hidden_tags and self.hidden:
            self.hidden -= 1
        if tag == "div":
            self.depth -= 1
            self.finished = self.depth == 0
        if not self.hidden and tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.depth and not self.hidden:
            self.parts.append(re.sub(r"[ \t\r\n\f]+", " ", data))

    def text(self):
        lines = (line.strip() for line in "".join(self.parts).splitlines())
        return "\n".join(line for line in lines if line)


# The URL goes through stdin as data. Redirects are reported without following them.
FETCH_PAGE = r"""
$ProgressPreference = 'SilentlyContinue'
[Console]::InputEncoding = [Text.Encoding]::UTF8
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$url = [Console]::ReadLine()
try {
    $options = @{UseBasicParsing=$true; MaximumRedirection=0; TimeoutSec=18; ErrorAction='SilentlyContinue'}
    if ($PSVersionTable.PSVersion.Major -ge 7) { $options.SkipHttpErrorCheck = $true }
    $r = Invoke-WebRequest -Uri $url @options
    if ($null -eq $r) { exit 2 }
    $status = [int]$r.StatusCode
    $location = @($r.Headers.Location)[0]
    $page = ''
    if ($status -eq 200) {
        $stream = $r.RawContentStream
        if ($stream.CanSeek) { $stream.Position = 0 }
        $reader = [IO.StreamReader]::new($stream, [Text.Encoding]::UTF8, $true)
        try { $page = $reader.ReadToEnd() } finally { $reader.Dispose() }
    }
} catch {
    $response = $_.Exception.Response
    if ($null -eq $response) { exit 2 }
    $status = [int]$response.StatusCode
    $location = @($response.Headers.Location)[0]
    $page = ''
}
$target = if ($location) { ([Uri]::new([Uri]$url, [string]$location)).AbsolutePath } else { '' }
[pscustomobject]@{code=$status;target=$target;page=$page} | ConvertTo-Json -Compress
"""


def _post_fields(source):
    """Read public WeChat photo/text post fields without running any page script."""

    def meta(key):
        match = re.search(r'<meta\s+property="og:' + key + r'"\s+content="([^"]*)"', source)
        return html.unescape(match[1]).strip() if match else ""

    def field(key):
        fields = set(re.findall(r"(?m)^\s*" + key + r":\s*'((?:[^'\\]|\\.)*)'", source))
        if len(fields) != 1:
            return ""
        raw = fields.pop()
        decoded = re.sub(r"\\x([a-fA-F0-9]{2})", lambda m: chr(int(m[1], 16)), raw)
        return html.unescape(decoded).strip()

    text, title = field("content_noencode"), meta("title")
    timestamp = field("create_timestamp")
    if not text or not timestamp.isdigit():
        return {}
    return dict(
        title=title or text.splitlines()[0][:80],
        text=text,
        bodyChars=len(text),
        status="readable",
        original=meta("url"),
        published=int(timestamp),
        publisher=field("nick_name"),
        author_id=field("user_name"),
    )


def check_url(value, shell, expected, *, include_text=False, profile=False):
    url = public_article_url(value)
    if not url:
        return {"status": "invalid_url"}
    result = {"url": url}
    try:
        response = subprocess.run(
            [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", FETCH_PAGE],
            input=(value if profile else url) + "\n",
            encoding="utf-8",
            capture_output=True,
            check=True,
            timeout=25,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        reply = json.loads(response.stdout)
    except (OSError, subprocess.SubprocessError, UnicodeError, json.JSONDecodeError):
        result["status"] = "request_failed"
        return result

    result = parse_reply(url, reply, expected, include_text=include_text)
    if profile and result["status"] == "no_article" and include_text and expected is None:
        result.update(_post_fields(reply["page"] or ""))
    elif profile and result["status"] == "readable":
        page = reply["page"]

        def variable(name):
            match = re.search(r"^\s*var " + name + r'\s*=\s*"([^"]*)";', page, re.M)
            return html.unescape(match[1]) if match else ""

        name = re.search(r'<a\b[^>]*\bid="js_name"[^>]*>(.*?)</a>', page, re.S)
        result.update(
            publisher=html.unescape(name[1]).strip() if name else "",
            author_id=variable("user_name"),
            original=variable("msg_link"),
            published=int(variable("ct")) if variable("ct").isdigit() else None,
        )
    return result


def parse_reply(url: str, reply: dict, expected: str | None, *, include_text: bool = False) -> dict:
    """Classify a fetched response for the Windows CLI and the platform API."""
    result = {"url": url}
    code = result["httpStatus"] = reply["code"]
    if 300 <= code < 400:
        result["status"] = (
            "verification_required" if "captcha" in (reply["target"] or "").lower() else "redirect"
        )
        return result
    if code != 200:
        result["status"] = "http_error"
        return result

    source = reply["page"] or ""
    heading = re.search(
        r"""<h[1-6]\b[^>]*\bid\s*=\s*["']activity-name["'][^>]*>(.*?)</h[1-6]>""",
        source,
        re.I | re.S,
    )
    title = html.unescape(re.sub(r"<[^>]*>", "", heading[1])).strip() if heading else ""
    parser = ArticleBody()
    parser.feed(source)
    parser.close()
    text = parser.text() if parser.finished else ""
    count = len(text)
    result.update(
        title=title, bodyChars=count, status="readable" if title and count else "no_article"
    )
    if expected is not None and result["status"] == "readable":
        result["titleMatches"] = "".join(title.split()) == "".join(expected.split())
        if not result["titleMatches"]:
            result["status"] = "title_mismatch"
    if include_text and result["status"] == "readable":
        result["text"] = text
    return result


def shell_path() -> str:
    """Resolve a PowerShell executable for public HTTP requests."""
    system_shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return shutil.which("pwsh.exe") or str(system_shell)


def read_public_article(url: str, title: str | None = None) -> dict:
    """Return text only for a readable first-party article matching the requested title."""
    return check_url(url, shell_path(), title, include_text=True)


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        description="逐条核验微信公开文章的标题和正文，输出 UTF-8 JSON。"
    )
    parser.add_argument("urls", nargs="+", metavar="文章链接")
    parser.add_argument("--title", help="单条核验时，与预期标题比对")
    args = parser.parse_args()
    if args.title is not None and len(args.urls) != 1:
        parser.error("--title 仅适用于单条链接")
    if sys.platform != "win32":
        parser.error("此工具适用于 Windows")
    system_shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    shell = shutil.which("pwsh.exe") or str(system_shell)
    checks = [check_url(url, shell, args.title) for url in args.urls]
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    return 0 if all(check["status"] == "readable" for check in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
