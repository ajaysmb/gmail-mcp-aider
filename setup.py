from setuptools import setup

setup(
    name="gmail-mcp",
    version="0.1.0",
    description="Gmail MCP Server for Claude Desktop",
    py_modules=["gmail_mcp_official"],
    install_requires=[
        "mcp>=1.6.0",
        "google-auth>=2.23.0",
        "google-auth-oauthlib>=1.0.0",
        "google-auth-httplib2>=0.2.0",
        "google-api-python-client>=2.100.0",
        "httpx>=0.27.0",
        "anyio>=4.5.0",
        "pydantic>=2.7.2",
    ],
    entry_points={
        "console_scripts": [
            "gmail-mcp=gmail_mcp_official:main",
        ],
    },
    python_requires=">=3.8",
)
