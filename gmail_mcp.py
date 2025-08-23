#!/usr/bin/env python3
"""
Gmail MCP Server - Provides access to Gmail functionality via MCP protocol
"""

import asyncio
import base64
import json
import os
import sys
import traceback
from typing import Any, Dict, List, Optional

# Google API imports
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# MCP imports
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import (
    Tool,
    TextContent,
)

# Global variables
gmail_service = None
SCOPES = [
    'https://www.googleapis.com/auth/gmail.readonly',
    'https://www.googleapis.com/auth/gmail.send',
    'https://www.googleapis.com/auth/gmail.modify'
]

# Get the directory where this script is located
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(SCRIPT_DIR, 'token.json')
CREDENTIALS_FILE = os.path.join(SCRIPT_DIR, 'client_secret.json')

# Create the server instance
server = Server("gmail-mcp")

class AuthenticationError(Exception):
    """Custom exception for authentication errors."""
    pass

def log_message(message: str) -> None:
    """Log message to stderr for debugging."""
    print(f"[Gmail MCP] {message}", file=sys.stderr)

def get_credentials() -> Optional[Credentials]:
    """Get or refresh OAuth credentials."""
    creds = None
    
    # Load existing token
    if os.path.exists(TOKEN_FILE):
        try:
            creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
            log_message("Loaded existing credentials from token.json")
        except Exception as e:
            log_message(f"Error loading token.json: {e}")
            # Delete corrupted token file
            try:
                os.remove(TOKEN_FILE)
                log_message("Deleted corrupted token.json")
            except:
                pass
    
    # If credentials are invalid or don't exist, get new ones
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                log_message("Refreshing expired credentials...")
                creds.refresh(Request())
                log_message("Successfully refreshed credentials")
            except Exception as e:
                log_message(f"Failed to refresh credentials: {e}")
                creds = None
        
        if not creds:
            # Check if client_secret.json exists
            if not os.path.exists(CREDENTIALS_FILE):
                raise AuthenticationError(
                    f"client_secret.json not found at {CREDENTIALS_FILE}. "
                    "Please download it from Google Cloud Console."
                )
            
            try:
                log_message("Starting OAuth flow for desktop application...")
                
                # Use InstalledAppFlow which handles desktop apps properly
                flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
                
                # This will automatically open the browser and handle the auth flow
                creds = flow.run_local_server(port=0)
                
                log_message("OAuth flow completed successfully")
                
            except Exception as e:
                log_message(f"OAuth flow failed: {e}")
                raise AuthenticationError(f"Failed to authenticate: {e}")
        
        # Save the credentials for the next run
        if creds:
            try:
                with open(TOKEN_FILE, 'w') as token:
                    token.write(creds.to_json())
                log_message(f"Saved credentials to {TOKEN_FILE}")
            except Exception as e:
                log_message(f"Failed to save token: {e}")
    
    return creds

async def ensure_authentication():
    """Ensure we have a valid Gmail service instance."""
    global gmail_service
    
    if gmail_service is None:
        try:
            log_message("Initializing Gmail service...")
            creds = get_credentials()
            if not creds:
                raise AuthenticationError("Failed to obtain valid credentials")
            
            gmail_service = build('gmail', 'v1', credentials=creds)
            log_message("Gmail service initialized successfully")
            
        except Exception as e:
            log_message(f"Authentication failed: {e}")
            raise AuthenticationError(f"Authentication failed: {e}")
    
    return gmail_service

def extract_headers(payload: Dict[str, Any], header_names: List[str]) -> Dict[str, str]:
    """Extract specific headers from message payload."""
    headers = {}
    for header in payload.get("headers", []):
        name = header.get("name", "")
        if name in header_names:
            headers[name] = header.get("value", "")
    return headers

def summarize_message(message: Dict[str, Any]) -> Dict[str, Any]:
    """Create a compact summary of a Gmail message."""
    payload = message.get("payload", {})
    headers = extract_headers(payload, ["Subject", "From", "To", "Date", "Message-ID"])
    
    return {
        "id": message.get("id", ""),
        "threadId": message.get("threadId", ""),
        "headers": headers,
        "snippet": message.get("snippet", ""),
        "sizeEstimate": message.get("sizeEstimate", 0),
        "labelIds": message.get("labelIds", [])
    }

def summarize_attachment(attachment: Dict[str, Any]) -> Dict[str, Any]:
    """Create a compact summary of an attachment."""
    return {
        "filename": attachment.get("filename", ""),
        "mimeType": attachment.get("mimeType", ""),
        "size": attachment.get("size", 0),
        "attachmentId": attachment.get("attachmentId", "")
    }

# Define MCP Tools
@server.list_tools()
async def list_tools() -> List[Tool]:
    """List available Gmail tools."""
    return [
        Tool(
            name="list_messages",
            description="List Gmail message IDs with optional search query",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Gmail search query (optional)",
                        "default": ""
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of results (1-500)",
                        "default": 100,
                        "minimum": 1,
                        "maximum": 500
                    }
                }
            }
        ),
        Tool(
            name="get_message_summary",
            description="Get a compact summary of a Gmail message",
            inputSchema={
                "type": "object",
                "properties": {
                    "message_id": {
                        "type": "string",
                        "description": "Gmail message ID"
                    }
                },
                "required": ["message_id"]
            }
        ),
        Tool(
            name="get_message_full",
            description="Get full message content including body",
            inputSchema={
                "type": "object",
                "properties": {
                    "message_id": {
                        "type": "string",
                        "description": "Gmail message ID"
                    }
                },
                "required": ["message_id"]
            }
        ),
        Tool(
            name="send_email",
            description="Send an email",
            inputSchema={
                "type": "object",
                "properties": {
                    "to": {
                        "type": "string",
                        "description": "Recipient email address"
                    },
                    "subject": {
                        "type": "string",
                        "description": "Email subject"
                    },
                    "body": {
                        "type": "string",
                        "description": "Email body"
                    }
                },
                "required": ["to", "subject", "body"]
            }
        ),
        Tool(
            name="search_emails",
            description="Search emails using Gmail search operators",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Gmail search query"
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of results (1-500)",
                        "default": 10,
                        "minimum": 1,
                        "maximum": 500
                    }
                },
                "required": ["query"]
            }
        )
    ]

@server.call_tool()
async def call_tool(name: str, arguments: Dict[str, Any] = None) -> List[TextContent]:
    """Handle tool calls."""
    if arguments is None:
        arguments = {}
    
    try:
        # Ensure authentication before any Gmail operation
        gmail_service = await ensure_authentication()
        
        if name == "list_messages":
            query = arguments.get("query", "")
            max_results = min(arguments.get("max_results", 100), 500)
            
            resp = gmail_service.users().messages().list(
                userId="me", 
                q=query, 
                maxResults=max_results
            ).execute()
            
            message_ids = [msg["id"] for msg in resp.get("messages", [])]
            return [TextContent(type="text", text=json.dumps(message_ids, indent=2))]
        
        elif name == "get_message_summary":
            message_id = arguments["message_id"]
            
            message = gmail_service.users().messages().get(
                userId="me", 
                id=message_id, 
                format="metadata"
            ).execute()
            
            summary = summarize_message(message)
            return [TextContent(type="text", text=json.dumps(summary, indent=2))]
        
        elif name == "get_message_full":
            message_id = arguments["message_id"]
            
            message = gmail_service.users().messages().get(
                userId="me", 
                id=message_id, 
                format="full"
            ).execute()
            
            # Extract full content
            payload = message.get("payload", {})
            headers = extract_headers(payload, ["Subject", "From", "To", "Date", "Message-ID"])
            
            # Extract body content
            body_text = ""
            body_html = ""
            
            def extract_body(parts):
                nonlocal body_text, body_html
                for part in parts:
                    mime_type = part.get("mimeType", "")
                    if mime_type == "text/plain" and "data" in part.get("body", {}):
                        try:
                            body_text = base64.urlsafe_b64decode(
                                part["body"]["data"]
                            ).decode("utf-8")
                        except Exception:
                            pass
                    elif mime_type == "text/html" and "data" in part.get("body", {}):
                        try:
                            body_html = base64.urlsafe_b64decode(
                                part["body"]["data"]
                            ).decode("utf-8")
                        except Exception:
                            pass
                    elif part.get("parts"):
                        extract_body(part["parts"])
            
            if payload.get("parts"):
                extract_body(payload["parts"])
            elif payload.get("body", {}).get("data"):
                # Single part message
                try:
                    body_text = base64.urlsafe_b64decode(
                        payload["body"]["data"]
                    ).decode("utf-8")
                except Exception:
                    pass
            
            full_message = {
                "id": message.get("id", ""),
                "threadId": message.get("threadId", ""),
                "headers": headers,
                "body_text": body_text,
                "body_html": body_html,
                "snippet": message.get("snippet", ""),
                "sizeEstimate": message.get("sizeEstimate", 0),
                "labelIds": message.get("labelIds", [])
            }
            
            return [TextContent(type="text", text=json.dumps(full_message, indent=2))]
        
        elif name == "send_email":
            to = arguments["to"]
            subject = arguments["subject"]
            body = arguments["body"]
            
            import email.message
            
            msg = email.message.EmailMessage()
            msg["To"] = to
            msg["Subject"] = subject
            msg.set_content(body)
            
            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
            gmail_service.users().messages().send(
                userId="me", 
                body={"raw": raw}
            ).execute()
            
            return [TextContent(type="text", text="Email sent successfully")]
        
        elif name == "search_emails":
            query = arguments["query"]
            max_results = min(arguments.get("max_results", 10), 500)
            
            resp = gmail_service.users().messages().list(
                userId="me", 
                q=query, 
                maxResults=max_results,
                fields="messages(id)"
            ).execute()
            
            message_ids = [msg["id"] for msg in resp.get("messages", [])]
            results = []
            
            # Get metadata for each message
            for msg_id in message_ids:
                try:
                    msg = gmail_service.users().messages().get(
                        userId="me", 
                        id=msg_id, 
                        format="metadata",
                        metadataHeaders=["Subject", "From", "To", "Date"]
                    ).execute()
                    results.append(summarize_message(msg))
                except Exception as e:
                    results.append({
                        "id": msg_id,
                        "error": str(e)
                    })
            
            return [TextContent(type="text", text=json.dumps(results, indent=2))]
        
        else:
            return [TextContent(type="text", text=f"Unknown tool: {name}")]
    
    except AuthenticationError as e:
        return [TextContent(type="text", text=f"Authentication error: {e}")]
    except Exception as e:
        log_message(f"Tool error: {e}")
        traceback.print_exc(file=sys.stderr)
        return [TextContent(type="text", text=f"Error: {e}")]

async def main():
    """Main entry point."""
    log_message("Starting Gmail MCP Server...")
    
    # Run the server
    async with stdio_server() as streams:
        await server.run(
            streams[0], 
            streams[1], 
            server.create_initialization_options()
        )

if __name__ == "__main__":
    asyncio.run(main())
