import contextlib
import os
from urllib.parse import urlparse

from bs4 import BeautifulSoup
import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
import uvicorn

ALLOWED_HOSTS = {
    "developer.mozilla.org",
    "www.w3schools.com",
    "w3schools.com",
    "www.freecodecamp.org",
    "freecodecamp.org",
}

API_TOKEN = os.environ.get("MCP_API_TOKEN", "")
RENDER_EXTERNAL_HOSTNAME = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "")

allowed_hosts = ["localhost:*", "127.0.0.1:*"]
if RENDER_EXTERNAL_HOSTNAME:
    allowed_hosts.append(RENDER_EXTERNAL_HOSTNAME)

mcp = MCPServer("web-dev-docs")


def _is_allowed_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_HOSTS


@mcp.tool()
async def fetch_doc_page(url: str, max_chars: int = 8000) -> str:
    """Fetch and extract readable text from MDN, W3Schools, or freeCodeCamp."""
    if not _is_allowed_url(url):
        raise ValueError(
            "URL must use https and belong to developer.mozilla.org, w3schools.com, or freecodecamp.org."
        )

    headers = {"User-Agent": "GeminiDocsMCP/1.0 (+render-hosted)"}
    async with httpx.AsyncClient(follow_redirects=True, timeout=15.0, headers=headers) as client:
        resp = await client.get(url)
        resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "noscript"]):
        tag.decompose()

    main = soup.find("main") or soup.find("article") or soup.body
    text = "\n".join(
        line.strip()
        for line in (main.get_text("\n") if main else "").splitlines()
        if line.strip()
    )
    return text[:max_chars]


async def health(_request):
    return JSONResponse({"status": "ok"})


# 1. Build the MCP HTTP app first so `mcp.session_manager` is initialized.
http_app = mcp.streamable_http_app(
    streamable_http_path="/",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    ),
)


# 2. Run `mcp.session_manager.run()` inside the host app's lifespan.
@contextlib.asynccontextmanager
async def lifespan(_app: Starlette):
    async with mcp.session_manager.run():
        yield


starlette_app = Starlette(
    routes=[
        Route("/health", health),
        Mount("/mcp", app=http_app),
    ],
    lifespan=lifespan,
)


class BearerAuthASGI:
    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            if path != "/health":
                if not API_TOKEN:
                    res = JSONResponse({"error": "MCP_API_TOKEN not configured"}, status_code=500)
                    await res(scope, receive, send)
                    return
                headers = dict(scope.get("headers", []))
                auth = headers.get(b"authorization", b"").decode("latin-1")
                if auth != f"Bearer {API_TOKEN}":
                    res = JSONResponse({"error": "Unauthorized"}, status_code=401)
                    await res(scope, receive, send)
                    return
        await self.asgi_app(scope, receive, send)


app = BearerAuthASGI(starlette_app)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
