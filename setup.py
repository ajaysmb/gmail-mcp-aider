from setuptools import setup, find_packages

setup(
    name="gmail-mcp",
    version="0.1.0",
    description="Gmail MCP Server for Claude Desktop",
    packages=find_packages(),
    install_requires=[
        "mcp",
        "google-auth",
        "google-auth-oauthlib",
        "google-auth-httplib2",
        "google-api-python-client",
    ],
    entry_points={
        "console_scripts": [
            "gmail-mcp=gmail_mcp:main",
        ],
    },
    python_requires=">=3.8",
)
