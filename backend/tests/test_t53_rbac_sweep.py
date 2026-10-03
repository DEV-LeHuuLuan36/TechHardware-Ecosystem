


from __future__ import annotations

import os
import sys
from typing import List, Tuple

import pytest
import httpx

# Ensure backend on sys.path.
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.main import app  # noqa: E402
from core.database import connect_to_mongo, close_mongo_connection  # noqa: E402


PUBLIC_PATHS = {
    # Root index — returns project metadata, no sensitive data.
    "/",
    # Health endpoints
    "/health",
    "/healthz",
    "/api/v1/health",
    "/api/v1/healthz",
    # Public auth
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    # FastAPI's auto-generated docs are not auth-protected by design.
    "/openapi.json",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
    # Public product images — served without auth so the Sales
    # Portal can render <img src=...> without a token. The route
    # constrains the path to ``[A-Za-z0-9_.-]{1,128}`` and only
    # allows known image extensions, so it cannot be used as a
    # generic directory reader.
    "/api/v1/uploads/products/{sku}/{filename}",
}


def _discover_routes() -> List[Tuple[str, str]]:


    schema = app.openapi()
    out: List[Tuple[str, str]] = []
    for path, methods in schema.get("paths", {}).items():
        for verb in methods:
            if verb.lower() not in ("get", "post", "put", "delete", "patch"):
                continue
            out.append((verb.upper(), path))
    return out


def _example_path_params(path: str) -> str:
    """Replace every ``{xxx}`` with a placeholder so the route matches.

    FastAPI returns 422 if a path template is unfilled; that would mask
    the auth check. Substituting valid-looking values ensures the request
    reaches the auth dependency first, which is what we want to test.
    """
    out = path
    for i, key in enumerate(_path_keys(path)):
        # Use a stable but distinct placeholder per key.
        out = out.replace("{" + key + "}", f"t53-placeholder-{key}")
    return out


def _path_keys(path: str) -> List[str]:
    keys: List[str] = []
    i = 0
    while i < len(path):
        if path[i] == "{":
            j = path.find("}", i)
            if j == -1:
                break
            keys.append(path[i + 1:j])
            i = j + 1
        else:
            i += 1
    return keys


                                                                     
ROUTES: List[Tuple[str, str]] = [
    (verb, path)
    for verb, path in _discover_routes()
    if path not in PUBLIC_PATHS
]


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest.mark.asyncio
@pytest.mark.parametrize("verb,path", ROUTES)
async def test_no_token_returns_401(verb: str, path: str):


    concrete_path = _example_path_params(path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.request(
            verb,
            concrete_path,
            # Deliberately NO Authorization header.
        )
    assert res.status_code == 401, (
        f"{verb} {path} accepted a request without a token "
        f"(got {res.status_code}, body: {res.text[:200]})"
    )


def test_route_count_at_least_one():
    """Sanity: at least one protected route exists. Catches an empty
    allowlist or an OpenAPI failure that would silently pass."""
    assert len(ROUTES) > 0, (
        "discovery returned 0 routes — check app.openapi() or the "
        "PUBLIC_PATHS allowlist (it may have swallowed everything)."
    )
