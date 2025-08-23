#!/usr/bin/env python3
"""
Gmail MCP Server - Optimized for token efficiency
"""

import asyncio
import base64
import json
import os
import sys
import traceback
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime, timedelta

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

# Cache for reducing redundant API calls
message_cache = {}
CACHE_TTL = 300  # 5 minutes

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
        except Exception as e:
            log_message(f"Token error: {e}")
            try:
                os.remove(TOKEN_FILE)
            except:
                pass
    
    # If credentials are invalid or don't exist, get new ones
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception:
                creds = None
        
        if not creds:
            if not os.path.exists(CREDENTIALS_FILE):
                raise AuthenticationError("client_secret.json not found")
            
            try:
                flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
                creds = flow.run_local_server(port=0)
            except Exception as e:
                raise AuthenticationError(f"Auth failed: {e}")
        
        # Save credentials
        if creds:
            try:
                with open(TOKEN_FILE, 'w') as token:
                    token.write(creds.to_json())
            except Exception:
                pass
    
    return creds

async def ensure_authentication():
    """Ensure we have a valid Gmail service instance."""
    global gmail_service
    
    if gmail_service is None:
        try:
            creds = get_credentials()
            if not creds:
                raise AuthenticationError("No valid credentials")
            
            gmail_service = build('gmail', 'v1', credentials=creds)
            
        except Exception as e:
            raise AuthenticationError(f"Auth failed: {e}")
    
    return gmail_service

def extract_essential_headers(headers: List[Dict]) -> Dict[str, str]:
    """Extract only essential headers efficiently."""
    essential = {"Subject", "From", "To", "Date"}
    result = {}
    
    for header in headers:
        name = header.get("name")
        if name in essential:
            result[name] = header.get("value", "")
            if len(result) == len(essential):  # Early exit when all found
                break
    
    return result

def is_cache_valid(cache_entry: Dict) -> bool:
    """Check if cache entry is still valid."""
    if not cache_entry:
        return False
    
    cache_time = cache_entry.get("timestamp", 0)
    return (datetime.now().timestamp() - cache_time) < CACHE_TTL

def get_cached_message(message_id: str) -> Optional[Dict]:
    """Get message from cache if valid."""
    if message_id in message_cache:
        entry = message_cache[message_id]
        if is_cache_valid(entry):
            return entry["data"]
        else:
            del message_cache[message_id]
    return None

def cache_message(message_id: str, data: Dict) -> None:
    """Cache message data."""
    message_cache[message_id] = {
        "data": data,
        "timestamp": datetime.now().timestamp()
    }

def create_minimal_summary(message: Dict) -> Dict[str, Any]:
    """Create ultra-compact message summary."""
    payload = message.get("payload", {})
    headers = extract_essential_headers(payload.get("headers", []))
    
    # Truncate long subjects and snippets
    subject = headers.get("Subject", "")[:100]
    snippet = message.get("snippet", "")[:150]
    
    return {
        "id": message.get("id"),
        "thread": message.get("threadId"),
        "from": headers.get("From", "")[:50],  # Truncate long email addresses
        "subject": subject,
        "snippet": snippet,
        "size": message.get("sizeEstimate", 0),
        "labels": len(message.get("labelIds", []))  # Just count, not full list
    }

def extract_body_efficiently(payload: Dict) -> Tuple[str, str]:
    """Extract body content with size limits."""
    body_text = ""
    body_html = ""
    MAX_BODY_SIZE = 50000  # Limit body size to ~50KB
    
    def extract_from_parts(parts, depth=0):
        nonlocal body_text, body_html
        if depth > 3:  # Prevent deep recursion
            return
            
        for part in parts:
            if len(body_text) > MAX_BODY_SIZE and len(body_html) > MAX_BODY_SIZE:
                return  # Stop processing if we have enough content
                
            mime_type = part.get("mimeType", "")
            body_data = part.get("body", {}).get("data")
            
            if body_data:
                try:
                    decoded = base64.urlsafe_b64decode(body_data).decode("utf-8")
                    if mime_type == "text/plain" and not body_text:
                        body_text = decoded[:MAX_BODY_SIZE]
                    elif mime_type == "text/html" and not body_html:
                        body_html = decoded[:MAX_BODY_SIZE]
                except Exception:
                    continue
            
            if part.get("parts"):
                extract_from_parts(part["parts"], depth + 1)
    
    if payload.get("parts"):
        extract_from_parts(payload["parts"])
    elif payload.get("body", {}).get("data"):
        try:
            decoded = base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8")
            body_text = decoded[:MAX_BODY_SIZE]
        except Exception:
            pass
    
    return body_text, body_html

def batch_get_messages(service, message_ids: List[str], format_type: str = "metadata") -> List[Dict]:
    """Efficiently batch get multiple messages."""
    # Use batch requests for better performance
    from googleapiclient.http import BatchHttpRequest
    
    results = []
    
    def add_result(request_id, response, exception):
        if exception:
            results.append({"id": request_id, "error": "fetch_failed"})
        else:
            results.append(response)
    
    # Process in batches of 100 (Gmail API limit)
    for i in range(0, len(message_ids), 100):
        batch_ids = message_ids[i:i+100]
        batch = BatchHttpRequest()
        
        for msg_id in batch_ids:
            # Check cache first
            cached = get_cached_message(msg_id)
            if cached and format_type == "metadata":
                results.append(cached)
                continue
                
            # Add to batch request with minimal fields
            if format_type == "metadata":
                fields = "id,threadId,payload/headers,snippet,sizeEstimate,labelIds"
            else:
                fields = "id,threadId,payload,snippet,sizeEstimate,labelIds"
                
            batch.add(
                service.users().messages().get(
                    userId="me", 
                    id=msg_id, 
                    format=format_type,
                    fields=fields
                ),
                callback=add_result,
                request_id=msg_id
            )
        
        if batch._requests:  # Only execute if there are requests
            batch.execute()
    
    return results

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
    """Handle tool calls with optimized responses."""
    if arguments is None:
        arguments = {}
    
    try:
        gmail_service = await ensure_authentication()
        
        if name == "list_messages":
            query = arguments.get("query", "")
            max_results = min(arguments.get("max_results", 100), 500)
            
            # Use minimal fields to reduce payload
            resp = gmail_service.users().messages().list(
                userId="me", 
                q=query, 
                maxResults=max_results,
                fields="messages/id"  # Only get IDs
            ).execute()
            
            message_ids = [msg["id"] for msg in resp.get("messages", [])]
            return [TextContent(type="text", text=json.dumps(message_ids))]
        
        elif name == "get_message_summary":
            message_id = arguments["message_id"]
            
            # Check cache first
            cached = get_cached_message(message_id)
            if cached:
                summary = create_minimal_summary(cached)
                return [TextContent(type="text", text=json.dumps(summary))]
            
            # Fetch with minimal fields
            message = gmail_service.users().messages().get(
                userId="me", 
                id=message_id, 
                format="metadata",
                fields="id,threadId,payload/headers,snippet,sizeEstimate,labelIds"
            ).execute()
            
            # Cache and return minimal summary
            cache_message(message_id, message)
            summary = create_minimal_summary(message)
            return [TextContent(type="text", text=json.dumps(summary))]
        
        elif name == "get_message_full":
            message_id = arguments["message_id"]
            
            message = gmail_service.users().messages().get(
                userId="me", 
                id=message_id, 
                format="full",
                fields="id,threadId,payload,snippet,sizeEstimate,labelIds"
            ).execute()
            
            payload = message.get("payload", {})
            headers = extract_essential_headers(payload.get("headers", []))
            body_text, body_html = extract_body_efficiently(payload)
            
            # Return compact full message
            full_message = {
                "id": message.get("id"),
                "thread": message.get("threadId"),
                "headers": headers,
                "body_text": body_text,
                "body_html": body_html,
                "snippet": message.get("snippet", "")[:150],  # Truncate snippet
                "size": message.get("sizeEstimate", 0)
            }
            
            return [TextContent(type="text", text=json.dumps(full_message))]
        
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
            
            return [TextContent(type="text", text="sent")]
        
        elif name == "search_emails":
            query = arguments["query"]
            max_results = min(arguments.get("max_results", 10), 500)
            
            # Get message IDs first
            resp = gmail_service.users().messages().list(
                userId="me", 
                q=query, 
                maxResults=max_results,
                fields="messages/id"
            ).execute()
            
            message_ids = [msg["id"] for msg in resp.get("messages", [])]
            
            # Batch get message summaries efficiently
            messages = batch_get_messages(gmail_service, message_ids, "metadata")
            
            # Create minimal summaries
            results = []
            for msg in messages:
                if "error" in msg:
                    results.append({"id": msg["id"], "error": msg["error"]})
                else:
                    # Cache successful results
                    cache_message(msg.get("id"), msg)
                    results.append(create_minimal_summary(msg))
            
            return [TextContent(type="text", text=json.dumps(results))]
        
        else:
            return [TextContent(type="text", text=f"Unknown tool: {name}")]
    
    except AuthenticationError as e:
        return [TextContent(type="text", text=f"Auth error: {e}")]
    except Exception as e:
        return [TextContent(type="text", text=f"Error: {str(e)[:100]}")]  # Truncate error messages

async def main():
    """Main entry point."""
    log_message("Starting optimized Gmail MCP Server...")
    
    # Run the server
    async with stdio_server() as streams:
        await server.run(
            streams[0], 
            streams[1], 
            server.create_initialization_options()
        )

if __name__ == "__main__":
    asyncio.run(main())
