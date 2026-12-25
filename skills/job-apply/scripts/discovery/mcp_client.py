#!/usr/bin/env python3
"""Minimal stdlib MCP Streamable-HTTP JSON-RPC client (no paid services)."""
from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from normalize import atomic_write_json

PROTOCOL_VERSION = "2025-03-26"


class McpError(RuntimeError):
    pass


class McpClient:
    def __init__(self, endpoint: str, timeout: int = 90, user_agent: str | None = None,
                 cache_dir: str | Path | None = None, cache_ttl_seconds: float = 86400):
        self.endpoint = endpoint
        self.timeout = timeout
        self.user_agent = user_agent or "job-discovery-pipeline/1.0"
        self._next_id = 1
        self._initialized = False
        self._session_id: str | None = None
        self._protocol_version = PROTOCOL_VERSION
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.cache_ttl_seconds = float(cache_ttl_seconds)
        self.cache_hits = 0
        self.request_count = 0

    def _headers(self) -> dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": self.user_agent,
            "MCP-Protocol-Version": self._protocol_version,
        }
        if self._session_id:
            h["Mcp-Session-Id"] = self._session_id
        return h

    def _cache_path(self, payload: dict) -> Path | None:
        if not self.cache_dir or payload.get("id") is None:
            return None
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        key = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{key}.json"

    def _post(self, payload: dict) -> dict:
        cpath = self._cache_path(payload)
        if cpath and cpath.exists():
            try:
                with cpath.open(encoding="utf-8") as fh:
                    cached = json.load(fh)
                if time.time() - float(cached.get("cached_at", 0)) <= self.cache_ttl_seconds:
                    self.cache_hits += 1
                    return cached.get("response") or {}
            except Exception:
                pass

        self.request_count += 1
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.endpoint, data=data, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                ctype = resp.headers.get("Content-Type", "")
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self._session_id = sid
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:1000]
            raise McpError(f"HTTP {exc.code} from {self.endpoint}: {body}") from exc
        except urllib.error.URLError as exc:
            raise McpError(f"Could not reach {self.endpoint}: {exc}") from exc

        if not raw.strip():
            response = {}
        elif "text/event-stream" in ctype.lower():
            response = self._parse_sse(raw)
        else:
            try:
                response = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise McpError(f"Non-JSON MCP response: {raw[:500]}") from exc
        if cpath:
            try:
                atomic_write_json(cpath, {
                    "cached_at": time.time(),
                    "payload": payload,
                    "response": response,
                })
            except Exception:
                pass
        return response

    @staticmethod
    def _parse_sse(raw: str) -> dict:
        for line in raw.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk:
                    try:
                        return json.loads(chunk)
                    except json.JSONDecodeError:
                        continue
        raise McpError("SSE response did not contain a JSON data event")

    def initialize(self) -> dict:
        if self._initialized:
            return {}
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "job-discovery-pipeline", "version": "1.0"},
            },
        }
        self._next_id += 1
        resp = self._post(payload)
        if "error" in resp:
            raise McpError(f"initialize failed: {resp['error']}")
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except McpError:
            pass
        self._initialized = True
        return resp.get("result") or {}

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        self.initialize()
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
        self._next_id += 1
        resp = self._post(payload)
        if "error" in resp:
            raise McpError(f"{name} failed: {resp['error']}")
        result = resp.get("result")
        if not isinstance(result, dict):
            raise McpError(f"{name} returned no result object")
        if result.get("isError"):
            text = result.get("content") or []
            raise McpError(f"{name} returned isError=True: {str(text)[:1000]}")
        return result

    @staticmethod
    def result_text(result: dict) -> str:
        parts = []
        for item in result.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text") or "")
        return "\n".join(parts)
