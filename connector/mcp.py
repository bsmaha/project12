"""The `/mcp` endpoint: Streamable HTTP, stateless, JSON responses only. Adapted from Dogear Studio's
(bsmaha/dogear, studio/ai/mcp.py): bearer-token auth bound to this resource (RFC 8707), JSON-RPC for MCP 2026-07-28
(`server/discover`, `_meta` version, `Mcp-Method`/`Mcp-Name` headers) and the 2025 versions still in use (`initialize`,
`ping`). 404 unless the connector is on, 405 to anything but POST, 403 to a browser Origin other than this site's.
A session cookie is never accepted here and a bearer request never creates a session. Every control is in `tools`."""
from __future__ import annotations

import base64
import json

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from . import oauth, tools

LATEST = "2026-07-28"
SUPPORTED = ("2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26")
LEGACY_DEFAULT = "2025-03-26"
META_VERSION = "io.modelcontextprotocol/protocolVersion"
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
HEADER_MISMATCH, UNSUPPORTED_VERSION = -32020, -32022
MAX_BODY = 64 * 1024
SERVER_INFO = {"name": "project12", "title": "Project12", "version": tools.CONTRACT}


class _Reject(Exception):
    def __init__(self, status, code, message, data=None, rid=None):
        super().__init__(message)
        self.status, self.code, self.message, self.data, self.rid = status, code, message, data, rid


def _error(rid, code, message, status=200, data=None):
    body = {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}
    if data is not None:
        body["error"]["data"] = data
    return JsonResponse(body, status=status)


def _result(rid, result):
    return JsonResponse({"jsonrpc": "2.0", "id": rid, "result": result})


def _challenge(error="", scope=""):
    parts = [f'resource_metadata="{settings.PUBLIC_BASE_URL}/.well-known/oauth-protected-resource/mcp"']
    if error:
        parts.append(f'error="{error}"')
    if scope:
        parts.append(f'scope="{scope}"')
    return "Bearer " + ", ".join(parts)


def _unauthorised(error=""):
    r = HttpResponse(status=401)
    r["WWW-Authenticate"] = _challenge(error)
    return r


def _prop(kind, rule):
    if kind == "int":
        return {"type": "integer", "minimum": rule[0], "maximum": rule[1]}
    if kind == "str":
        return {"type": "string", "maxLength": rule}
    if kind == "date":
        return {"type": "string", "format": "date"}
    if kind == "ids":
        return {"type": "array", "maxItems": rule, "minItems": 1, "items": {"type": "string", "maxLength": 36}}
    if kind == "items":
        from wellness.ai import ITEM_SCHEMA
        return {"type": "array", "maxItems": rule, "minItems": 1, "items": ITEM_SCHEMA}
    if kind.startswith("ops:"):
        from wellness.ai import json_schema
        items = dict(json_schema([kind[4:]])["properties"]["operations"]["items"])
        return {"type": "array", "maxItems": rule, "minItems": 1, "items": {**items, "required": ["op"]}}
    from coach.proposals import JSON_SCHEMA
    return {"type": "array", "maxItems": rule, "minItems": 1,
            "items": JSON_SCHEMA["properties"]["operations"]["items"]}


def _describe(t):
    props = {k: _prop(kind, rule) for k, (kind, _req, rule) in t.params.items()}
    schema = {"type": "object", "properties": props, "additionalProperties": False}
    required = [k for k, (_kind, req, _rule) in t.params.items() if req]
    if required:
        schema["required"] = required
    return {"name": t.name, "title": t.title, "description": t.summary, "inputSchema": schema,
            "annotations": {"readOnlyHint": not t.write, "destructiveHint": False, "idempotentHint": True,
                            "openWorldHint": False}}


def _authenticate(request):
    from oauth2_provider.oauth2_backends import get_oauthlib_core
    if request.META.get("HTTP_AUTHORIZATION", "")[:7].lower() != "bearer ":
        return None
    valid, r = get_oauthlib_core().verify_request(request, scopes=[])
    token = getattr(r, "access_token", None) if valid else None
    if token is None or list(token.resource or []) != [oauth.resource_uri()]:
        return None
    return token


def _origin_ok(request):
    origin = request.headers.get("Origin")
    return not origin or origin.rstrip("/").lower() == settings.PUBLIC_BASE_URL.lower()


def _decode_header(value):
    if value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2]).decode()
        except (ValueError, UnicodeDecodeError):
            return "\0"
    return value


def _version(request, msg):
    rid = msg.get("id")
    header = request.headers.get("MCP-Protocol-Version")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    in_body = meta.get(META_VERSION)
    if header and in_body and header != in_body:
        raise _Reject(400, HEADER_MISMATCH, "MCP-Protocol-Version does not match _meta.", rid=rid)
    if msg.get("method") == "initialize":
        return params.get("protocolVersion") or header or LEGACY_DEFAULT
    version = header or in_body or LEGACY_DEFAULT
    if version not in SUPPORTED:
        raise _Reject(400, UNSUPPORTED_VERSION, "Unsupported protocol version.",
                      data={"supported": list(SUPPORTED), "requested": version}, rid=rid)
    if version >= LATEST:
        if request.headers.get("Mcp-Method") != msg.get("method"):
            raise _Reject(400, HEADER_MISMATCH, "Mcp-Method must match the method.", rid=rid)
        if msg.get("method") == "tools/call":
            name = request.headers.get("Mcp-Name")
            if name is None or _decode_header(name) != params.get("name"):
                raise _Reject(400, HEADER_MISMATCH, "Mcp-Name must match the tool name.", rid=rid)
    return version


def _call_tool(caller, params):
    args = params.get("arguments")
    args = {} if args is None else args
    if not isinstance(args, dict):
        raise _Reject(200, INVALID_PARAMS, "arguments must be an object.")
    name = params.get("name")
    try:
        result = tools.call(caller, str(name), args)
    except tools.ToolError as e:
        if e.code == "insufficient_scope":
            r = _error(None, INVALID_PARAMS, e.message, status=403)
            r["WWW-Authenticate"] = _challenge("insufficient_scope", tools.TOOLS[name].scope)
            return r
        if e.code == "unknown_tool":
            raise _Reject(200, INVALID_PARAMS, f"Unknown tool: {name}") from e
        return {"content": [{"type": "text", "text": e.message}],
                "structuredContent": {"error": e.code, "message": e.message}, "isError": True}
    image = result.pop("image", None)
    if image is not None:  # no structuredContent: some clients then leave the picture out
        return {"content": [{"type": "image", "data": base64.b64encode(image).decode(), "mimeType": "image/jpeg"},
                            {"type": "text", "text": json.dumps(result, default=str)}], "isError": False}
    return {"content": [{"type": "text", "text": json.dumps(result, default=str)}], "structuredContent": result,
            "isError": False}


@csrf_exempt
@never_cache  # bearer calls have no session, so NoStorePrivateMiddleware does not cover them
def endpoint(request):
    if not tools.enabled():
        return HttpResponse(status=404)
    if not _origin_ok(request):
        return _error(None, INVALID_REQUEST, "Origin not allowed.", status=403)
    if request.method != "POST":
        r = HttpResponse(status=405)
        r["Allow"] = "POST"
        return r
    token = _authenticate(request)
    if token is None:
        return _unauthorised("invalid_token" if request.META.get("HTTP_AUTHORIZATION") else "")
    caller = tools.Caller(user=token.user, scopes=frozenset((token.scope or "").split()) & frozenset(tools.SCOPES),
                          application=token.application, token=token.pk)
    if len(request.body or b"") > MAX_BODY:
        return _error(None, INVALID_REQUEST, "Request too large.", status=413)
    try:
        msg = json.loads(request.body or b"")
    except ValueError:
        return _error(None, PARSE_ERROR, "Parse error.", status=400)
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _error(None, INVALID_REQUEST, "Expected one JSON-RPC message.", status=400)
    method, rid = msg.get("method"), msg.get("id")
    if not isinstance(method, str):
        if "result" in msg or "error" in msg:
            return HttpResponse(status=202)
        return _error(rid, INVALID_REQUEST, "Missing method.", status=400)
    try:
        version = _version(request, msg)
        if "id" not in msg:
            return HttpResponse(status=202)
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        return _dispatch(caller, version, method, rid, params)
    except _Reject as r:
        return _error(r.rid if r.rid is not None else rid, r.code, r.message, r.status, r.data)


def _dispatch(caller, version, method, rid, params):
    complete = {"resultType": "complete"}
    capabilities = {"tools": {"listChanged": False}}
    if method == "initialize" and version < LATEST:
        asked = params.get("protocolVersion")
        chosen = asked if asked in SUPPORTED and asked < LATEST else SUPPORTED[1]
        return _result(rid, {"protocolVersion": chosen, "capabilities": capabilities, "serverInfo": SERVER_INFO,
                             "instructions": tools.BOUNDS})
    if method == "server/discover":
        return _result(rid, {**complete, "supportedVersions": list(SUPPORTED), "capabilities": capabilities,
                             "serverInfo": SERVER_INFO, "instructions": tools.BOUNDS, "ttlMs": 3_600_000,
                             "cacheScope": "public"})
    if method == "ping" and version < LATEST:
        return _result(rid, {})
    if method == "tools/list":
        return _result(rid, {**complete, "tools": [_describe(t) for t in tools.visible(caller)], "ttlMs": 60_000,
                             "cacheScope": "private"})
    if method == "tools/call":
        out = _call_tool(caller, params)
        return out if isinstance(out, HttpResponse) else _result(rid, {**complete, **out})
    return _error(rid, METHOD_NOT_FOUND, "Method not found.", status=404 if version >= LATEST else 200)
