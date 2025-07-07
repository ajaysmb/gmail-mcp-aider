import pathlib
from typing import List, Dict
from mcp.server.fastmcp import FastMCP
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send"]

mcp = FastMCP(
    title="Gmail MCP",
    description="Expose basic Gmail actions to any MCP client",
)

def get_service():
    token_path = pathlib.Path("token.json")
    creds = Credentials.from_authorized_user_file(token_path, SCOPES) if token_path.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
            creds = flow.run_local_server(port=8080)
        token_path.write_text(creds.to_json())
    return build("gmail", "v1", credentials=creds)

svc = get_service()

@mcp.tool()
def list_messages(query: str = "", max_results: int = 10) -> List[str]:
    """Return up to `max_results` message IDs matching `query`."""
    resp = svc.users().messages().list(userId="me", q=query, maxResults=max_results).execute()
    return [msg["id"] for msg in resp.get("messages", [])]

@mcp.tool()
def get_message(message_id: str) -> Dict:
    """Fetch a full Gmail message by ID."""
    return svc.users().messages().get(userId="me", id=message_id, format="full").execute()

@mcp.tool()
def send_email(to: str, subject: str, body: str, confirm: bool = True) -> str:
    """Send an email (requires confirmation unless `confirm` is False)."""
    if confirm:
        raise RuntimeError("Confirmation required before sending email.")
    import base64, email.message
    msg = email.message.EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    svc.users().messages().send(userId="me", body={"raw": raw}).execute()
    return "sent"

if __name__ == "__main__":
    mcp.run()
