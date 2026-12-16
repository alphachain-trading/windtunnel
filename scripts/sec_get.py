"""Fetch one SEC EDGAR document with the User-Agent that SEC requires (#317, #329).

SEC rejects requests without a declared User-Agent (HTTP 403). The value is read from the
environment variable `SEC_USER_AGENT` (your name and email) and sent unchanged, apart from
surrounding whitespace; there is no default and no prompt. The body is written unchanged as
bytes to stdout, or to `--output`. The filing is not parsed. One call makes one request; the
caller stays under SEC's limit of 10 requests per second.

Only `https` URLs on a host ending in `.sec.gov` are fetched, so the contact in
`SEC_USER_AGENT` is not sent to any other host.

Exit codes: 0 the body is written; 2 wrong usage, `SEC_USER_AGENT` unset or blank, a URL that
is not `https` on `*.sec.gov`, an HTTP error status, or a request that failed or whose body
was cut off, a User-Agent that is not a valid header value, or an output file that cannot
be written. When the fetch fails nothing is written to stdout or to the output file; a failed
write may leave a partial file.

Usage: SEC_USER_AGENT="<your name> <your email>" python scripts/sec_get.py <url>
       [-o <file, relative to the project root or absolute>]
"""

from __future__ import annotations

import argparse
import http.client
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USER_AGENT_VARIABLE = "SEC_USER_AGENT"
HOST_SUFFIX = ".sec.gov"
TIMEOUT = 60  # seconds; without it a stalled connection blocks forever


class FetchError(Exception):
    """The document cannot be fetched; the message is printed on stderr."""


def user_agent() -> str:
    """The declared User-Agent from the environment; unset or blank is an error."""
    value = os.environ.get(USER_AGENT_VARIABLE, "").strip()
    if not value:
        raise FetchError(f"{USER_AGENT_VARIABLE} is not set; set it to your name and email")
    return value


def checked_url(url: str) -> str:
    """`url` if it is `https` on a host ending in `.sec.gov`, else an error."""
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not host.endswith(HOST_SUFFIX):
        raise FetchError(f"only https URLs on *{HOST_SUFFIX} are fetched, not {url}")
    return url


def fetch(url: str) -> bytes:
    """The body of one GET of `url`; the User-Agent is checked before the URL."""
    agent = user_agent()
    request = urllib.request.Request(checked_url(url), headers={"User-Agent": agent})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body: bytes = response.read()
    except urllib.error.HTTPError as exc:  # before OSError, which it subclasses
        raise FetchError(f"HTTP {exc.code} {exc.reason} for {url}") from exc
    except (OSError, http.client.HTTPException, ValueError) as exc:  # ValueError: bad header
        raise FetchError(f"request failed for {url}: {exc!r}") from exc
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("url", help="an https URL on *.sec.gov")
    parser.add_argument(
        "-o", "--output", help="write the body here, relative to the project root or absolute"
    )
    args = parser.parse_args(argv)
    try:
        body = fetch(args.url)
    except FetchError as exc:
        print(f"sec_get: {exc}", file=sys.stderr)
        return 2
    if args.output is None:
        sys.stdout.buffer.write(body)
    else:
        target = ROOT / args.output
        try:
            target.write_bytes(body)
        except OSError as exc:
            print(f"sec_get: cannot write {target}: {exc!r}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
