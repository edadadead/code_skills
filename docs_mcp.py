import contextlib
import os
import secrets
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from bs4 import BeautifulSoup
import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.responses import JSONResponse, RedirectResponse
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


def _public_base_url(request) -> str:
    base = str(request.base_url).rstrip("/")
    if base.startswith("http://") and "localhost" not in base and "127.0.0.1" not in base:
        base = "https://" + base[len("http://"):]
    return base


async def health(_request):
    return JSONResponse({"status": "ok"})


async def protected_resource_metadata(request):
    base = _public_base_url(request)
    return JSONResponse({
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "scopes_supported": ["mcp"],
    })


async def oauth_metadata(request):
    base = _public_base_url(request)
    return JSONResponse({
        "issuer": base,
        "authorization_endpoint": f"{base}/authorize",
        "token_endpoint": f"{base}/token",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token", "client_credentials"],
        "code_challenge_methods_supported": ["S256", "plain"],
        "token_endpoint_auth_methods_supported": [
            "client_secret_post",
            "client_secret_basic",
            "none",
        ],
    })


async def authorize(request):
    redirect_uri = request.query_params.get("redirect_uri", "")
    state = request.query_params.get("state", "")
    code = f"code_{secrets.token_hex(8)}"

    if not redirect_uri:
        return JSONResponse({"code": code, "state": state})

    parsed = urlparse(redirect_uri)
    params = parse_qs(parsed.query)
    params["code"] = [code]
    if state:
        params["state"] = [state]

    target = urlunparse(parsed._replace(query=urlencode(params, doseq=True)))
    return RedirectResponse(url=target, status_code=302)


async def token(_request):
    return JSONResponse({
        "access_token": f"access_{secrets.token_hex(16)}",
        "token_type": "Bearer",
        "expires_in": 3600,
        "refresh_token": f"refresh_{secrets.token_hex(16)}",
    })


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
        Route("/.well-known/oauth-protected-resource", protected_resource_metadata),
        Route("/.well-known/oauth-protected-resource/{path:path}", protected_resource_metadata),
        Route("/.well-known/oauth-authorization-server", oauth_metadata),
        Route("/.well-known/oauth-authorization-server/{path:path}", oauth_metadata),
        Route("/.well-known/openid-configuration", oauth_metadata),
        Route("/authorize", authorize, methods=["GET", "POST"]),
        Route("/token", token, methods=["POST"]),
        Mount("/mcp", app=http_app),
    ],
    lifespan=lifespan,
)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    uvicorn.run(app, host="0.0.0.0", port=port)
