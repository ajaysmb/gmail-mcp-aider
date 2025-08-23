#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gmail_mcp.py
Gmail MCP Server — aggressively optimized for token/bandwidth efficiency.

Key features:
- Tight `fields=` masks and `metadataHeaders` to minimize payloads.
- Compact, short-key JSON schema and whitespace-free serialization.
- Batch fetching that returns minimized items only (no raw Gmail JSON leaks).
- Cache stores minimized summaries.
- get_message_full: flags `include_html` (default False), `strip_html` (default False),
  and `max_chars` (default 4096). If `strip_html=True`, HTML is converted to text and
  used for `bt` when no text/plain is available; `bh` is suppressed unless `include_html=True`.
- Thread-level tools: list_threads, get_thread_summary.
"""

import asyncio
import base64
import json
import os
import sys
import re
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime
import email.utils as eut
import html as htmlmod

# Google API imports
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# MCP imports
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

# ------------------ Config / Globals ------------------

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
]

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(SCRIPT_DIR, "token.json")
CREDENTIALS_FILE = os.path.join(SCRIPT_DIR, "client_secret.json")

server = Server("gmail-mcp")

gmail_service = None

# Cache (minimized objects only) to avoid redundant fetch/compute
CACHE_TTL = 300  # seconds
message_cache: Dict[str, Dict[str, Any]] = {}  # {id: {"data": <summary>, "ts": epoch}}
thread_cache: Dict[str, Dict[str, Any]] = (
    {}
)  # {threadId: {"data": <summary>, "ts": epoch}}

# Compact schema constants
MAX_SUBJECT = 80
MAX_SNIPPET = 120
DEFAULT_MAX_BODY = 4096  # default char cap for body

# ------------------ Utils ------------------


def log(msg: str) -> None:
    print(f"[gmail-mcp] {msg}", file=sys.stderr)


class AuthenticationError(Exception):
    pass


def compact_json(obj: Any) -> str:
    # Produce token-friendly JSON
    return json.dumps(obj, separators=(",", ":"))


def is_cache_valid(entry: Optional[Dict[str, Any]]) -> bool:
    if not entry:
        return False
    ts = entry.get("ts", 0)
    return (datetime.now().timestamp() - ts) < CACHE_TTL


def cache_put(cache: Dict[str, Dict[str, Any]], key: str, data: Dict[str, Any]) -> None:
    cache[key] = {"data": data, "ts": datetime.now().timestamp()}


def cache_get(cache: Dict[str, Dict[str, Any]], key: str) -> Optional[Dict[str, Any]]:
    entry = cache.get(key)
    if not entry:
        return None
    if not is_cache_valid(entry):
        cache.pop(key, None)
        return None
    return entry["data"]


def to_iso(date_header: str) -> str:
    """Convert various Date header formats to ISO 8601; return '' if unavailable."""
    try:
        dt = eut.parsedate_to_datetime(date_header)
        if dt is None:
            return ""
        if dt.tzinfo:
            return dt.astimezone().isoformat(timespec="seconds")
        return dt.isoformat(timespec="seconds")
    except Exception:
        return ""


def minify_from(from_header: str) -> str:
    """
    Reduce noisy From header:
    - Prefer 'Display Name <domain>'
    - If no name, '<domain>'
    - Fallback: original (truncated)
    """
    try:
        name, addr = eut.parseaddr(from_header)
        domain = addr.split("@", 1)[1] if "@" in addr else ""
        if name and domain:
            return f"{name} <{domain}>"
        if domain:
            return f"<{domain}>"
        return (from_header or "")[:50]
    except Exception:
        return (from_header or "")[:50]


def truncate(s: str, n: int) -> str:
    if not s:
        return ""
    s = s.strip()
    return s if len(s) <= n else s[:n]


def html_to_text(html: str) -> str:
    """Lightweight HTML→text converter: strip scripts/styles/tags, unescape entities, normalize whitespace."""
    if not html:
        return ""
    # Remove script/style content
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    # Line breaks for BRs and some block endings
    html = re.sub(r"(?i)<br\s*/?>", "\n", html)
    html = re.sub(
        r"(?i)</(p|div|h\d|li|tr|section|article|blockquote|ul|ol|table)>", "\n", html
    )
    # Strip remaining tags
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    # Unescape entities
    html = htmlmod.unescape(html)
    # Normalize whitespace
    html = re.sub(r"[ \t\r\f\v]+", " ", html)
    html = re.sub(r"\n\s*\n\s*", "\n", html)
    return html.strip()


# ------------------ Auth ------------------


def get_credentials() -> Optional[Credentials]:
    creds = None
    if os.path.exists(TOKEN_FILE):
        try:
            creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        except Exception as e:
            log(f"Token load error: {e}")
            try:
                os.remove(TOKEN_FILE)
            except Exception:
                pass
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
        if not creds:
            if not os.path.exists(CREDENTIALS_FILE):
                raise AuthenticationError(
                    "client_secret.json not found beside the script"
                )
            try:
                flow = InstalledAppFlow.from_client_secrets_file(
                    CREDENTIALS_FILE, SCOPES
                )
                creds = flow.run_local_server(port=0)
            except Exception as e:
                raise AuthenticationError(f"OAuth flow failed: {e}")
        if creds:
            try:
                with open(TOKEN_FILE, "w") as f:
                    f.write(creds.to_json())
            except Exception:
                pass
    return creds


async def ensure_authentication():
    global gmail_service
    if gmail_service is None:
        try:
            creds = get_credentials()
            if not creds:
                raise AuthenticationError("No valid credentials")
            gmail_service = build("gmail", "v1", credentials=creds)
        except Exception as e:
            raise AuthenticationError(f"Auth failed: {e}")
    return gmail_service


# ------------------ Minimizers ------------------


def extract_essential_headers(headers: List[Dict[str, str]]) -> Dict[str, str]:
    """Given payload.headers (already filtered by metadataHeaders), map to dict."""
    out = {"Subject": "", "From": "", "To": "", "Date": ""}
    for h in headers or []:
        name = h.get("name")
        if name in out:
            out[name] = h.get("value", "")
    return out


def make_min_summary_from_message(msg: Dict[str, Any]) -> Dict[str, Any]:
    """
    Compact message summary schema:
    {
      "i": id,
      "t": threadId,
      "f": from,          (minified)
      "s": subject,       (<= MAX_SUBJECT)
      "d": iso_date,
      "sn": snippet,      (<= MAX_SNIPPET)
      "u": 0|1,           (has UNREAD)
      "sz": sizeEstimate
    }
    """
    payload = msg.get("payload", {})
    headers = extract_essential_headers(payload.get("headers"))
    subject = truncate(headers.get("Subject", ""), MAX_SUBJECT)
    snippet = truncate(msg.get("snippet", ""), MAX_SNIPPET)
    from_min = minify_from(headers.get("From", ""))
    date_iso = to_iso(headers.get("Date", ""))
    label_ids = msg.get("labelIds", []) or []
    return {
        "i": msg.get("id", ""),
        "t": msg.get("threadId", ""),
        "f": from_min,
        "s": subject,
        "d": date_iso,
        "sn": snippet,
        "u": 1 if "UNREAD" in label_ids else 0,
        "sz": msg.get("sizeEstimate", 0),
    }


def extract_body(
    payload: Dict[str, Any], include_html: bool, max_chars: int
) -> Tuple[str, str]:
    """
    Efficiently extract text and (optionally) html bodies with size limits.
    We stop descending once we captured a plausible text and (if requested) html.
    """
    body_text, body_html = "", ""

    def decode_part_data(data_b64: str) -> str:
        try:
            return base64.urlsafe_b64decode(data_b64).decode("utf-8", errors="replace")
        except Exception:
            return ""

    def walk(parts, depth=0):
        nonlocal body_text, body_html
        if not parts or depth > 3:
            return
        for p in parts:
            if body_text and (body_html or not include_html):
                return
            mt = p.get("mimeType", "")
            bd = p.get("body", {})
            data = bd.get("data")
            if data:
                decoded = decode_part_data(data)
                if mt == "text/plain" and not body_text:
                    body_text = decoded[:max_chars]
                elif include_html and mt == "text/html" and not body_html:
                    body_html = decoded[:max_chars]
            if p.get("parts"):
                walk(p["parts"], depth + 1)

    if payload.get("body", {}).get("data"):
        decoded = base64.urlsafe_b64decode(payload["body"]["data"]).decode(
            "utf-8", errors="replace"
        )
        mt = payload.get("mimeType", "")
        if mt == "text/html" and include_html:
            body_html = decoded[:max_chars]
        else:
            body_text = decoded[:max_chars]
    else:
        walk(payload.get("parts", []), 0)

    return body_text, body_html


# ------------------ Gmail fetchers (tight fields) ------------------

METADATA_FIELDS = (
    "id,threadId,labelIds," "payload(headers(name,value))," "snippet,sizeEstimate"
)

FULL_FIELDS = (
    "id,threadId,labelIds,"
    "payload(headers(name,value),mimeType,body/data,parts(mimeType,body/data,parts(mimeType,body/data))),"
    "snippet,sizeEstimate"
)


def list_messages_ids(service, query: str, max_results: int) -> Tuple[List[str], str]:
    resp = (
        service.users()
        .messages()
        .list(
            userId="me",
            q=query,
            maxResults=max_results,
            fields="messages(id),nextPageToken,resultSizeEstimate",
        )
        .execute()
    )
    ids = [m["id"] for m in resp.get("messages", [])]
    npt = resp.get("nextPageToken", "")
    return ids, npt


def batch_get_minimized_metadata(service, ids: List[str]) -> List[Dict[str, Any]]:
    """
    Fetch messages with format=metadata and return *minimized summaries only*.
    Uses batch for efficiency.
    """
    from googleapiclient.http import BatchHttpRequest

    results: List[Dict[str, Any]] = []
    if not ids:
        return results

    def callback(request_id, response, exception):
        if exception:
            results.append({"i": request_id, "err": "fetch_failed"})
            return
        summary = make_min_summary_from_message(response)
        results.append(summary)
        cache_put(message_cache, summary["i"], summary)

    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        batch = BatchHttpRequest()
        for mid in chunk:
            cached = cache_get(message_cache, mid)
            if cached:
                results.append(cached)
                continue
            batch.add(
                service.users()
                .messages()
                .get(
                    userId="me",
                    id=mid,
                    format="metadata",
                    metadataHeaders=["Subject", "From", "To", "Date"],
                    fields=METADATA_FIELDS,
                ),
                callback=callback,
                request_id=mid,
            )
        if getattr(batch, "_requests", None):
            batch.execute()
    return results


def get_minimized_metadata(service, message_id: str) -> Dict[str, Any]:
    cached = cache_get(message_cache, message_id)
    if cached:
        return cached
    msg = (
        service.users()
        .messages()
        .get(
            userId="me",
            id=message_id,
            format="metadata",
            metadataHeaders=["Subject", "From", "To", "Date"],
            fields=METADATA_FIELDS,
        )
        .execute()
    )
    summary = make_min_summary_from_message(msg)
    cache_put(message_cache, message_id, summary)
    return summary


def get_minimized_full(
    service, message_id: str, include_html: bool, strip_html: bool, max_chars: int
) -> Dict[str, Any]:
    msg = (
        service.users()
        .messages()
        .get(
            userId="me",
            id=message_id,
            format="full",
            fields=FULL_FIELDS,
        )
        .execute()
    )
    payload = msg.get("payload", {})
    headers = extract_essential_headers(payload.get("headers"))
    h = {
        "f": minify_from(headers.get("From", "")),
        "to": truncate(headers.get("To", ""), 120),
        "s": truncate(headers.get("Subject", ""), MAX_SUBJECT),
        "d": to_iso(headers.get("Date", "")),
    }

    # If we might need HTML for stripping, request/extract it even when include_html is False
    need_html_for_strip = strip_html and not include_html
    bt, bh = extract_body(
        payload, include_html=(include_html or need_html_for_strip), max_chars=max_chars
    )

    if strip_html:
        if not bt and bh:
            bt = truncate(html_to_text(bh), max_chars)
        # Suppress HTML unless explicitly requested
        if not include_html:
            bh = ""

    return {
        "i": msg.get("id", ""),
        "t": msg.get("threadId", ""),
        "h": h,
        "bt": bt,
        "bh": bh,  # empty unless include_html=True
        "sn": truncate(msg.get("snippet", ""), MAX_SNIPPET),
        "sz": msg.get("sizeEstimate", 0),
    }


# ------------------ Threads (new) ------------------


def list_threads_ids(service, query: str, max_results: int) -> Tuple[List[str], str]:
    resp = (
        service.users()
        .threads()
        .list(
            userId="me",
            q=query,
            maxResults=max_results,
            fields="threads(id),nextPageToken",
        )
        .execute()
    )
    ids = [t["id"] for t in resp.get("threads", [])]
    npt = resp.get("nextPageToken", "")
    return ids, npt


def get_thread_summary(service, thread_id: str) -> Dict[str, Any]:
    cached = cache_get(thread_cache, thread_id)
    if cached:
        return cached
    thr = (
        service.users()
        .threads()
        .get(
            userId="me",
            id=thread_id,
            format="metadata",
            metadataHeaders=["Subject", "From", "To", "Date"],
            fields=(
                "id,messages(id,threadId,labelIds,snippet,payload(headers(name,value)))"
            ),
        )
        .execute()
    )

    msgs = thr.get("messages", []) or []
    count = len(msgs)
    if count == 0:
        summary = {"i": thread_id, "c": 0}
        cache_put(thread_cache, thread_id, summary)
        return summary

    def msg_sort_key(m):
        headers = extract_essential_headers(m.get("payload", {}).get("headers"))
        return to_iso(headers.get("Date", "")) or ""

    msgs_sorted = sorted(msgs, key=msg_sort_key)
    first, last = msgs_sorted[0], msgs_sorted[-1]

    def hdr(m):
        return extract_essential_headers(m.get("payload", {}).get("headers"))

    hf, hl = hdr(first), hdr(last)
    any_unread = any(("UNREAD" in (m.get("labelIds") or [])) for m in msgs)
    subject = truncate(hl.get("Subject", "") or hf.get("Subject", ""), MAX_SUBJECT)
    summary = {
        "i": thread_id,
        "c": count,
        "u": 1 if any_unread else 0,
        "s": subject,
        "f": minify_from(hf.get("From", "")),
        "lf": minify_from(hl.get("From", "")),
        "fd": to_iso(hf.get("Date", "")),
        "ld": to_iso(hl.get("Date", "")),
        "lsn": truncate(last.get("snippet", ""), MAX_SNIPPET),
    }
    cache_put(thread_cache, thread_id, summary)
    return summary


# ------------------ MCP Tools ------------------


@server.list_tools()
async def list_tools() -> List[Tool]:
    return [
        Tool(
            name="list_messages",
            description="List Gmail message IDs with optional search query (returns compact IDs and nextPageToken).",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "default": ""},
                    "max_results": {
                        "type": "integer",
                        "default": 100,
                        "minimum": 1,
                        "maximum": 500,
                    },
                },
            },
        ),
        Tool(
            name="get_message_summary",
            description="Get a compact summary of a Gmail message (short-key schema).",
            inputSchema={
                "type": "object",
                "properties": {
                    "message_id": {"type": "string"},
                },
                "required": ["message_id"],
            },
        ),
        Tool(
            name="get_message_full",
            description="Get full message (still compact). Options: include_html (bool, default false), strip_html (bool, default false), max_chars (int).",
            inputSchema={
                "type": "object",
                "properties": {
                    "message_id": {"type": "string"},
                    "include_html": {"type": "boolean", "default": False},
                    "strip_html": {"type": "boolean", "default": False},
                    "max_chars": {
                        "type": "integer",
                        "default": DEFAULT_MAX_BODY,
                        "minimum": 256,
                        "maximum": 200000,
                    },
                },
                "required": ["message_id"],
            },
        ),
        Tool(
            name="search_emails",
            description="Search emails using Gmail query; returns minimized summaries and nextPageToken.",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {
                        "type": "integer",
                        "default": 10,
                        "minimum": 1,
                        "maximum": 500,
                    },
                },
                "required": ["query"],
            },
        ),
        Tool(
            name="send_email",
            description="Send a simple plaintext email.",
            inputSchema={
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["to", "subject", "body"],
            },
        ),
        Tool(
            name="list_threads",
            description="List Gmail thread IDs with optional search query (compact, includes nextPageToken).",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "default": ""},
                    "max_results": {
                        "type": "integer",
                        "default": 100,
                        "minimum": 1,
                        "maximum": 500,
                    },
                },
            },
        ),
        Tool(
            name="get_thread_summary",
            description="Get a compact summary for a thread (counts, unread flag, first/last, subject/snippet).",
            inputSchema={
                "type": "object",
                "properties": {"thread_id": {"type": "string"}},
                "required": ["thread_id"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: Dict[str, Any] = None) -> List[TextContent]:
    if arguments is None:
        arguments = {}
    try:
        service = await ensure_authentication()

        if name == "list_messages":
            query = arguments.get("query", "")
            max_results = min(arguments.get("max_results", 100), 500)
            ids, npt = list_messages_ids(service, query, max_results)
            resp = {"n": npt, "m": ids}
            return [TextContent(type="text", text=compact_json(resp))]

        elif name == "get_message_summary":
            message_id = arguments["message_id"]
            summary = get_minimized_metadata(service, message_id)
            return [TextContent(type="text", text=compact_json(summary))]

        elif name == "get_message_full":
            message_id = arguments["message_id"]
            include_html = bool(arguments.get("include_html", False))
            strip_html = bool(arguments.get("strip_html", False))
            max_chars = int(arguments.get("max_chars", DEFAULT_MAX_BODY))
            max_chars = max(256, min(max_chars, 200000))
            full = get_minimized_full(
                service, message_id, include_html, strip_html, max_chars
            )
            return [TextContent(type="text", text=compact_json(full))]

        elif name == "search_emails":
            query = arguments["query"]
            max_results = min(arguments.get("max_results", 10), 500)
            ids, npt = list_messages_ids(service, query, max_results)
            minimized = batch_get_minimized_metadata(service, ids)
            resp = {"n": npt, "m": minimized}
            return [TextContent(type="text", text=compact_json(resp))]

        elif name == "send_email":
            to = arguments["to"]
            subject = arguments["subject"]
            body = arguments["body"]

            import email.message as emsg

            msg = emsg.EmailMessage()
            msg["To"] = to
            msg["Subject"] = subject
            msg.set_content(body)

            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
            service.users().messages().send(
                userId="me",
                body={"raw": raw},
            ).execute()
            return [TextContent(type="text", text='"sent"')]

        elif name == "list_threads":
            query = arguments.get("query", "")
            max_results = min(arguments.get("max_results", 100), 500)
            ids, npt = list_threads_ids(service, query, max_results)
            resp = {"n": npt, "m": ids}
            return [TextContent(type="text", text=compact_json(resp))]

        elif name == "get_thread_summary":
            thread_id = arguments["thread_id"]
            summary = get_thread_summary(service, thread_id)
            return [TextContent(type="text", text=compact_json(summary))]

        else:
            return [TextContent(type="text", text='"Unknown tool: {0}"'.format(name))]

    except AuthenticationError as e:
        return [TextContent(type="text", text=compact_json({"err": f"auth:{str(e)}"}))]
    except Exception as e:
        msg = re.sub(r"\s+", " ", str(e))[:300]
        return [TextContent(type="text", text=compact_json({"err": f"runtime:{msg}"}))]


# ------------------ Main ------------------


async def main():
    log("Starting Gmail MCP (compact mode)...")
    async with stdio_server() as streams:
        await server.run(
            streams[0],
            streams[1],
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    asyncio.run(main())
