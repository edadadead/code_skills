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


http_app = mcp.streamable_http_app(
    streamable_http_path="/",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
    ),
)


@contextlib.asynccontextmanager
async def lifespan(_app: Starlette):
    async with mcp.session_manager.run():
        yield


app = Starlette(
    routes=[
        Route("/health", health),
        Mount("/mcp", app=http_app),
    ],
    lifespan=lifespan,
)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
