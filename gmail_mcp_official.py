.get("sizeEstimate", 0),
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
            name="get_message_attachments",
            description="List attachments for a message",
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
            name="download_attachment",
            description="Download an attachment and save it",
            inputSchema={
                "type": "object",
                "properties": {
                    "message_id": {
                        "type": "string",
                        "description": "Gmail message ID"
                    },
                    "attachment_id": {
                        "type": "string", 
                        "description": "Attachment ID"
                    },
                    "filename": {
                        "type": "string",
                        "description": "Filename to save as"
                    },
                    "save_path": {
                        "type": "string",
                        "description": "Directory to save to",
                        "default": "./downloads"
                    }
                },
                "required": ["message_id", "attachment_id", "filename"]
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
                    },
                    "confirm": {
                        "type": "boolean",
                        "description": "Require confirmation before sending",
                        "default": True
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
        ),
        Tool(
            name="bulk_process_messages",
            description="Process multiple messages at once with summaries",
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
                        "default": 50,
                        "minimum": 1,
                        "maximum": 500
                    }
                }
            }
        ),
        Tool(
            name="get_latest_email",
            description="Get the most recent email",
            inputSchema={
                "type": "object",
                "properties": {}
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
        
        elif name == "get_message_attachments":
            message_id = arguments["message_id"]
            
            message = gmail_service.users().messages().get(
                userId="me", 
                id=message_id, 
                format="full"
            ).execute()
            
            attachments = []
            
            def extract_attachments(parts):
                for part in parts:
                    if part.get("filename") and part.get("body", {}).get("attachmentId"):
                        attachments.append(summarize_attachment({
                            "filename": part["filename"],
                            "mimeType": part["mimeType"],
                            "size": part["body"].get("size", 0),
                            "attachmentId": part["body"]["attachmentId"],
                        }))
                    elif part.get("parts"):
                        extract_attachments(part["parts"])
            
            if message.get("payload", {}).get("parts"):
                extract_attachments(message["payload"]["parts"])
            
            return [TextContent(type="text", text=json.dumps(attachments, indent=2))]
        
        elif name == "download_attachment":
            message_id = arguments["message_id"]
            attachment_id = arguments["attachment_id"]
            filename = arguments["filename"]
            save_path = arguments.get("save_path", "./downloads")
            
            os.makedirs(save_path, exist_ok=True)
            
            attachment = gmail_service.users().messages().attachments().get(
                userId="me", 
                messageId=message_id, 
                id=attachment_id
            ).execute()
            
            file_data = base64.urlsafe_b64decode(attachment["data"])
            file_path = os.path.join(save_path, filename)
            
            with open(file_path, "wb") as f:
                f.write(file_data)
            
            result = f"Downloaded {filename} to {file_path} ({len(file_data)} bytes)"
            return [TextContent(type="text", text=result)]
        
        elif name == "send_email":
            to = arguments["to"]
            subject = arguments["subject"]
            body = arguments["body"]
            confirm = arguments.get("confirm", True)
            
            if confirm:
                return [TextContent(
                    type="text", 
                    text="Confirmation required. Set 'confirm' to false to actually send the email."
                )]
            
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
        
        elif name == "bulk_process_messages":
            query = arguments.get("query", "")
            max_results = min(arguments.get("max_results", 50), 500)
            
            # Get message IDs
            resp = gmail_service.users().messages().list(
                userId="me", 
                q=query, 
                maxResults=max_results
            ).execute()
            
            message_ids = [msg["id"] for msg in resp.get("messages", [])]
            results = {
                "total_messages": len(message_ids),
                "messages": []
            }
            
            # Process each message
            for msg_id in message_ids:
                try:
                    msg = gmail_service.users().messages().get(
                        userId="me", 
                        id=msg_id, 
                        format="metadata",
                        metadataHeaders=["Subject", "From", "To", "Date"]
                    ).execute()
                    results["messages"].append(summarize_message(msg))
                except Exception as e:
                    results["messages"].append({
                        "id": msg_id,
                        "error": str(e)
                    })
            
            return [TextContent(type="text", text=json.dumps(results, indent=2))]
        
        elif name == "get_latest_email":
            resp = gmail_service.users().messages().list(
                userId="me", 
                maxResults=1
            ).execute()
            
            messages = resp.get("messages", [])
            if not messages:
                return [TextContent(type="text", text="No messages found")]
            
            message = gmail_service.users().messages().get(
                userId="me", 
                id=messages[0]["id"], 
                format="metadata"
            ).execute()
            
            summary = summarize_message(message)
            return [TextContent(type="text", text=json.dumps(summary, indent=2))]
        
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
