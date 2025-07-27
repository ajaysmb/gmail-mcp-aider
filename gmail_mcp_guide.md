# Gmail MCP Server – Step‑by‑Step Guide

## 0. Decide what the server should do
* **Define a minimal tool‑set** – e.g.  
  `list_messages(query)`, `get_message(id)`, `send_email(to, subject, body, confirm=True)`
* **Map each action to a Gmail scope** – for example:  
  * Read‑only → `https://www.googleapis.com/auth/gmail.readonly`  
  * Full access (send/delete) → `https://mail.google.com/`

---

## 1. Google Cloud & OAuth set‑up
1. Create (or reuse) a Google Cloud project.  
2. **Enable the Gmail API**.  
3. Configure **OAuth consent screen** → *User type = External* → save.  
4. Create an **OAuth 2.0 “Desktop” client ID**; download `client_secret.json`.  
5. Keep the default installed‑app redirect (`http://localhost:<random‑port>`).

---

## 2. Local Python environment
```bash
python -m venv .venv && source .venv/bin/activate
pip install "mcp[cli]" google-api-python-client google-auth-oauthlib google-auth-httplib2 uv
```

---

## 3. Skeleton server (`gmail_mcp.py`)
```python
import pathlib
from typing import List, Dict
from mcp.server.fastmcp import FastMCP, tool
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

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
            creds = flow.run_local_server(port=0)
        token_path.write_text(creds.to_json())
    return build("gmail", "v1", credentials=creds)

svc = get_service()

@tool
def list_messages(query: str = "", max_results: int = 10) -> List[str]:
    """Return up to `max_results` message IDs matching `query`."""
    resp = svc.users().messages().list(userId="me", q=query, maxResults=max_results).execute()
    return [msg["id"] for msg in resp.get("messages", [])]

@tool
def get_message(message_id: str) -> Dict:
    """Fetch a full Gmail message by ID."""
    return svc.users().messages().get(userId="me", id=message_id, format="full").execute()

@tool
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
```

---

## 4. First‑run authentication
```bash
uv run gmail_mcp.py
```
A browser window opens for OAuth; the script saves `token.json`.

---

## 5. Test with an MCP client
**Claude Desktop example**
```json
{
  "mcpServers": {
    "gmail": { "command": "uv", "args": ["run", "gmail_mcp.py"] }
  }
}
```
Any other MCP‑aware client can launch the same command over stdio.

---

## 6. Safety & maintenance tips
| Area | Minimal action |
| --- | --- |
| Scopes | Keep read‑only until you add send/delete. |
| Rate limits | Catch `HttpError` 429 and back‑off. |
| Logging | Avoid logging full message bodies. |
| Secret files | `.gitignore` `client_secret.json` and `token.json`. |
| Updates | Pin `mcp` and Google libs to exact versions. |

---

## 7. Next ideas
* Add `stream_message_chunks` to fetch large bodies incrementally.  
* Implement `list_labels`, `create_draft`, or smart summaries.  
* Support multiple Gmail accounts by parameterising the credential path.