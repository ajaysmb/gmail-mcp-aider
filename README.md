# Gmail MCP Server

A Model Context Protocol (MCP) server that provides Gmail integration for Claude Desktop.

## Features

- List Gmail messages with optional search queries (up to 500 messages)
- Get full message details by ID
- Bulk process multiple messages with metadata extraction
- List and download email attachments
- Send emails (with confirmation)
- Search emails using Gmail search operators (via `search_emails`)

## Setup

1. Install the package:
```bash
pip install -e .
```

2. Set up Google OAuth:
   - Go to Google Cloud Console
   - Create a new project or select existing
   - Enable Gmail API
   - Create OAuth 2.0 credentials
   - Download as `client_secret.json` in this directory
   - Add `http://localhost:8080/` as authorized redirect URI

3. Configure Claude Desktop by adding to your config file:

```json
{
  "mcpServers": {
    "gmail": {
      "command": "gmail-mcp",
      "args": []
    }
  }
}
```

## Testing

Run in test mode to verify Gmail connection:
```bash
gmail-mcp test
```
