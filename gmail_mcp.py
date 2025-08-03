import pathlib
import base64
import os
import sys
import traceback
from typing import List, Dict, Optional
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

# Gmail service will be initialized later to avoid blocking on import
svc = None


def get_service():
    """Initialize and return the Gmail service."""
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
            except RefreshError:
                print("Starting new OAuth flow via console...", file=sys.stderr)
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
        else:
            print("Starting new OAuth flow via console...", file=sys.stderr)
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


def _extract_headers(payload: dict, header_names: List[str]) -> Dict[str, str]:
    """Extract specific headers from message payload."""
    headers = {}
    for header in payload.get("headers", []):
        name = header.get("name", "").lower()
        if name in [h.lower() for h in header_names]:
            headers[name] = header.get("value", "")
    return headers


def _summarize_message(message: Dict) -> Dict:
    """Create a compact summary of a message for LLM consumption."""
    payload = message.get("payload", {})
    headers = _extract_headers(payload, ["Subject", "From", "To", "Date"])
    
    # Get snippet or create one from body if needed
    snippet = message.get("snippet", "")
    if not snippet and "parts" in payload:
        # Try to get text content for snippet
        for part in payload["parts"]:
            if part.get("mimeType") == "text/plain" and "body" in part:
                data = part["body"].get("data", "")
                if data:
                    try:
                        snippet = base64.urlsafe_b64decode(data).decode("utf-8")[:200]
                    except:
                        snippet = "[Could not decode content]"
                    break
    
    return {
        "id": message.get("id", ""),
        "threadId": message.get("threadId", ""),
        "subject": headers.get("subject", ""),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "date": headers.get("date", ""),
        "snippet": snippet[:300],  # Limit snippet length
        "sizeEstimate": message.get("sizeEstimate", 0),
        "labelIds": message.get("labelIds", [])
    }


def _summarize_attachment(attachment: Dict) -> Dict:
    """Create a compact summary of an attachment."""
    return {
        "filename": attachment.get("filename", ""),
        "mimeType": attachment.get("mimeType", ""),
        "size": attachment.get("size", 0),
        "attachmentId": attachment.get("attachmentId", "")
    }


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
def get_message_summary(message_id: str) -> Dict:
    """Fetch a compact summary of a Gmail message by ID."""
    # Use metadata format to reduce data transfer
    message = (
        svc.users().messages().get(userId="me", id=message_id, format="metadata").execute()
    )
    return _summarize_message(message)


@mcp.tool()
def get_message_full_summary(message_id: str) -> Dict:
    """Fetch a full summary of a Gmail message including body snippet."""
    # Use full format only when needed
    message = (
        svc.users().messages().get(userId="me", id=message_id, format="full").execute()
    )
    return _summarize_message(message)


@mcp.tool()
def get_message_attachments_summary(message_id: str) -> List[Dict]:
    """Get list of attachments for a message with their metadata."""
    # Use minimal format for attachments
    message = svc.users().messages().get(userId="me", id=message_id, format="full").execute()
    attachments = []

    def extract_attachments(parts):
        for part in parts:
            if part.get("filename") and part.get("body", {}).get("attachmentId"):
                attachments.append(_summarize_attachment({
                    "filename": part["filename"],
                    "mimeType": part["mimeType"],
                    "size": part["body"].get("size", 0),
                    "attachmentId": part["body"]["attachmentId"],
                }))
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
def bulk_process_messages_summary(
    query: str = "", max_results: int = 50
) -> Dict:
    """Process multiple messages at once, returning compact summaries."""
    message_ids = list_messages(query, max_results)
    results = {
        "total_messages": len(message_ids),
        "messages": [],
    }

    for msg_id in message_ids:
        try:
            # Use metadata format for efficient data transfer
            msg = svc.users().messages().get(
                userId="me", 
                id=msg_id, 
                format="metadata",
                metadataHeaders=["Subject", "From", "To", "Date"]
            ).execute()
            results["messages"].append(_summarize_message(msg))
        except Exception as e:
            results["messages"].append({
                "id": msg_id, 
                "error": str(e)
            })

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
def search_emails_summary(query: str, max_results: int = 10) -> List[Dict]:
    """Search emails using Gmail search operators, returning compact summaries."""
    if max_results > 500:
        max_results = 500  # Gmail API limit
    results = []

    resp = (
        svc.users()
        .messages()
        .list(
            userId="me", 
            q=query, 
            maxResults=max_results,
            fields="messages(id)"  # Only request IDs to minimize data
        )
        .execute()
    )
    
    message_ids = [msg["id"] for msg in resp.get("messages", [])]
    
    # Get metadata for each message
    for msg_id in message_ids:
        try:
            msg = svc.users().messages().get(
                userId="me", 
                id=msg_id, 
                format="metadata",
                metadataHeaders=["Subject", "From", "To", "Date"]
            ).execute()
            results.append(_summarize_message(msg))
        except Exception as e:
            results.append({
                "id": msg_id,
                "error": str(e)
            })

    return results


@mcp.tool()
def get_latest_email_summary() -> Dict:
    """Get a compact summary of the most recent Gmail message."""
    ids = list_messages(max_results=1)
    if not ids:
        return {}
    return get_message_summary(ids[0])


# ——— OAuth helper tools ———
@mcp.tool()
def authenticate() -> dict:
    """Initiate OAuth flow, return URL for user authentication."""
    client_secret_path = pathlib.Path(__file__).parent / "client_secret.json"
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret_path), SCOPES)
    auth_url, _ = flow.authorization_url(access_type="offline", prompt="consent")
    return {"auth_url": auth_url}


@mcp.tool()
def complete_auth(code: str) -> str:
    """Complete OAuth flow with provided code and save credentials."""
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
    """Main entry point for the Gmail MCP server."""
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
                msg = get_message_summary(messages[0])
                print(f"First message summary: {msg}")
        except Exception as e:
            print(f"Error: {e}")
            traceback.print_exc()
    else:
        try:
            print("Gmail MCP Server starting...", file=sys.stderr, flush=True)
            print(
                "Available tools: list_messages, get_message_summary, get_message_full_summary, get_message_attachments_summary, download_attachment, bulk_process_messages_summary, send_email",
                file=sys.stderr,
            )
            mcp.run()
        except Exception as e:
            print(f"Error starting MCP server: {e}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            raise


if __name__ == "__main__":
    # Initialize the service before running
    try:
        svc = get_service()
    except Exception as e:
        print(f"Failed to initialize Gmail service: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
        
    main()
