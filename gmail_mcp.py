import pathlib
import base64
import os
from typing import List, Dict, Optional, Union
from mcp.server.fastmcp import FastMCP
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google.auth.exceptions import RefreshError
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]

mcp = FastMCP(
    title="Gmail MCP",
    description="Expose basic Gmail actions to any MCP client",
)


def get_service():
    import sys

    print("Initializing Gmail service...", file=sys.stderr)
    print(f"Working directory: {os.getcwd()}", file=sys.stderr)

    # Use absolute paths relative to script location
    script_dir = pathlib.Path(__file__).parent
    token_path = script_dir / "token.json"
    client_secret_path = script_dir / "client_secret.json"

    print(f"Looking for token.json at: {token_path}", file=sys.stderr)
    print(f"Looking for client_secret.json at: {client_secret_path}", file=sys.stderr)

    if not client_secret_path.exists():
        print(
            f"ERROR: client_secret.json not found at {client_secret_path}",
            file=sys.stderr,
        )
        raise FileNotFoundError(f"client_secret.json not found at {client_secret_path}")

    creds = (
        Credentials.from_authorized_user_file(token_path, SCOPES)
        if token_path.exists()
        else None
    )

    if not creds or not creds.valid:
        print("Credentials invalid or missing, starting OAuth flow...", file=sys.stderr)
        if creds and creds.expired and creds.refresh_token:
            try:
                print("Refreshing expired credentials...", file=sys.stderr)
                creds.refresh(Request())
            except Exception as e:
                print(
                    f"Refresh failed: {e}, starting new OAuth flow...",
                    file=sys.stderr,
                    flush=True,
                )
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(client_secret_path), SCOPES
                )
                # Console-based auth flow
                auth_url, _ = flow.authorization_url(prompt="consent")
                print(
                    f"Please visit this URL and provide authorization code: {auth_url}",
                    file=sys.stderr,
                    flush=True,
                )
                code = input("Enter authorization code: ")
                flow.fetch_token(code=code)
                creds = flow.credentials
            print("Refreshing expired credentials...", file=sys.stderr)
            try:
                creds.refresh(Request())
            except RefreshError:
                print("Starting new OAuth flow via local server...", file=sys.stderr)
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(client_secret_path), SCOPES
                )
                creds = flow.run_local_server(port=8080)
        else:
            print("Starting new OAuth flow via local server...", file=sys.stderr)
            flow = InstalledAppFlow.from_client_secrets_file(
                str(client_secret_path), SCOPES
            )
            # Console-based auth flow
            auth_url, _ = flow.authorization_url(prompt="consent")
            print(
                f"Please visit this URL and provide authorization code: {auth_url}",
                file=sys.stderr,
                flush=True,
            )
            code = input("Enter authorization code: ")
            flow.fetch_token(code=code)
            creds = flow.credentials
        token_path.write_text(creds.to_json())
        print("Credentials saved successfully", file=sys.stderr)
    else:
        print("Using existing valid credentials", file=sys.stderr)

    service = build("gmail", "v1", credentials=creds)
    print("Gmail service initialized successfully", file=sys.stderr)
    return service


# Gmail service will be initialized later to avoid blocking on import
svc = None


@mcp.tool()
def list_messages(query: str = "", max_results: int = 100) -> List[str]:
    """Return up to `max_results` message IDs matching `query`. Can handle up to 500 messages."""
    if max_results > 500:
        max_results = 500  # Gmail API limit
    resp = (
        svc.users()
        .messages()
        .list(userId="me", q=query, maxResults=max_results)
        .execute()
    )
    return [msg["id"] for msg in resp.get("messages", [])]


@mcp.tool()
def get_message(message_id: str) -> Dict:
    """Fetch a full Gmail message by ID."""
    return (
        svc.users().messages().get(userId="me", id=message_id, format="full").execute()
    )


@mcp.tool()
def get_message_attachments(message_id: str) -> List[Dict]:
    """Get list of attachments for a message with their metadata."""
    message = svc.users().messages().get(userId="me", id=message_id).execute()
    attachments = []

    def extract_attachments(parts):
        for part in parts:
            if part.get("filename") and part.get("body", {}).get("attachmentId"):
                attachments.append(
                    {
                        "filename": part["filename"],
                        "mimeType": part["mimeType"],
                        "size": part["body"].get("size", 0),
                        "attachmentId": part["body"]["attachmentId"],
                    }
                )
            elif part.get("parts"):
                extract_attachments(part["parts"])

    if "parts" in message["payload"]:
        extract_attachments(message["payload"]["parts"])

    return attachments


@mcp.tool()
def download_attachment(
    message_id: str, attachment_id: str, filename: str, save_path: str = "./downloads"
) -> str:
    """Download an attachment and save it to the specified path."""
    os.makedirs(save_path, exist_ok=True)

    attachment = (
        svc.users()
        .messages()
        .attachments()
        .get(userId="me", messageId=message_id, id=attachment_id)
        .execute()
    )

    file_data = base64.urlsafe_b64decode(attachment["data"])
    file_path = os.path.join(save_path, filename)

    with open(file_path, "wb") as f:
        f.write(file_data)

    return f"Downloaded {filename} to {file_path} ({len(file_data)} bytes)"


@mcp.tool()
def bulk_process_messages(
    query: str = "", max_results: int = 50, include_attachments: bool = False
) -> Dict:
    """Process multiple messages at once, optionally including attachment info."""
    message_ids = list_messages(query, max_results)
    results = {
        "total_messages": len(message_ids),
        "messages": [],
        "total_attachments": 0,
    }

    for msg_id in message_ids:
        try:
            msg = get_message(msg_id)
            msg_info = {
                "id": msg_id,
                "subject": "",
                "from": "",
                "date": "",
                "snippet": msg.get("snippet", ""),
                "attachments": [],
            }

            # Extract headers
            headers = msg.get("payload", {}).get("headers", [])
            for header in headers:
                name = header.get("name", "").lower()
                if name == "subject":
                    msg_info["subject"] = header.get("value", "")
                elif name == "from":
                    msg_info["from"] = header.get("value", "")
                elif name == "date":
                    msg_info["date"] = header.get("value", "")

            # Get attachments if requested
            if include_attachments:
                attachments = get_message_attachments(msg_id)
                msg_info["attachments"] = attachments
                results["total_attachments"] += len(attachments)

            results["messages"].append(msg_info)

        except Exception as e:
            results["messages"].append({"id": msg_id, "error": str(e)})

    return results


@mcp.tool()
def send_email(to: str, subject: str, body: str, confirm: bool = True) -> str:
    """Send an email (requires confirmation unless `confirm` is False)."""
    if confirm:
        raise RuntimeError("Confirmation required before sending email.")
    import email.message

    msg = email.message.EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    svc.users().messages().send(userId="me", body={"raw": raw}).execute()
    return "sent"


@mcp.tool()
def search_emails(query: str, max_results: int = 10) -> List[Dict]:
    """Search emails using Gmail search operators."""
    if max_results > 500:
        max_results = 500  # Gmail API limit
    results = []
    page_token = None

    while True:
        resp = (
            svc.users()
            .messages()
            .list(userId="me", q=query, maxResults=max_results, pageToken=page_token)
            .execute()
        )
        ids = resp.get("messages", [])

        if not ids:
            break  # Exit if no messages are found

        for msg in ids:
            msg_id = msg["id"]
            msg_data = (
                svc.users()
                .messages()
                .get(
                    userId="me",
                    id=msg_id,
                    format="metadata",
                    metadataHeaders=["Subject", "From", "Date"],
                )
                .execute()
            )
            headers = msg_data.get("payload", {}).get("headers", [])
            entry = {"id": msg_id, "snippet": msg_data.get("snippet", "")}
            for header in headers:
                name = header.get("name", "").lower()
                if name == "subject":
                    entry["subject"] = header.get("value", "")
                elif name == "from":
                    entry["from"] = header.get("value", "")
                elif name == "date":
                    entry["date"] = header.get("value", "")
            results.append(entry)

        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    return results


@mcp.tool()
def get_latest_email() -> Dict:
    """Get the most recent Gmail message."""
    ids = list_messages(max_results=1)
    if not ids:
        return {}
    return get_message(ids[0])


# ——— New OAuth helper tools ———
@mcp.tool()
def authenticate() -> dict:
    """Initiate OAuth flow, return URL for user authentication."""
    import pathlib

    client_secret_path = pathlib.Path(__file__).parent / "client_secret.json"
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret_path), SCOPES)
    auth_url, _ = flow.authorization_url(access_type="offline", prompt="consent")
    return {"auth_url": auth_url}


@mcp.tool()
def complete_auth(code: str) -> str:
    """Complete OAuth flow with provided code and save credentials."""
    import pathlib
    from googleapiclient.discovery import build

    script_dir = pathlib.Path(__file__).parent
    client_secret_path = script_dir / "client_secret.json"
    token_path = script_dir / "token.json"
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret_path), SCOPES)
    flow.fetch_token(code=code)
    creds = flow.credentials
    token_path.write_text(creds.to_json())
    global svc
    svc = build("gmail", "v1", credentials=creds)
    return "Authentication successful, credentials saved."


def main():
    import sys
    import traceback
    import pathlib

    # Redirect stderr to a log file
    script_dir = pathlib.Path(__file__).parent
    log_path = script_dir / "gmail_mcp.log"
    try:
        sys.stderr = open(log_path, "a")
    except Exception as e:
        print(
            f"ERROR: Could not redirect stderr to {log_path}: {e}", file=sys.__stderr__
        )

    # Add stderr logging for Claude Desktop
    print("Gmail MCP Server initializing...", file=sys.stderr, flush=True)
    # Debug: show invocation arguments
    print(f"Command line args: {sys.argv}", file=sys.stderr, flush=True)

    if len(sys.argv) > 1 and sys.argv[1] == "test":
        # Test mode - try the functions directly
        print("Testing Gmail MCP...")
        try:
            messages = list_messages(max_results=5)
            print(f"Found {len(messages)} messages: {messages}")
            if messages:
                msg = get_message(messages[0])
                print(
                    f"First message subject: {msg.get('payload', {}).get('headers', [{}])[0].get('value', 'No subject')}"
                )
        except Exception as e:
            print(f"Error: {e}")
            traceback.print_exc()
    else:
        try:
            print("Gmail MCP Server starting...", file=sys.stderr, flush=True)
            print(
                "Available tools: list_messages, get_message, get_message_attachments, download_attachment, bulk_process_messages, send_email",
                file=sys.stderr,
            )
            mcp.run()
        except Exception as e:
            print(f"Error starting MCP server: {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            raise


if __name__ == "__main__":
    main()
