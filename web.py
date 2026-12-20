from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

import aiohttp
from aiohttp import web
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("temp-mail-web")
BASE_URL = "https://grabmail.io/api/v1/"
ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "public"
API_SPEC = ROOT / "openapi.json"
API_DOCS = ROOT / "API.md"
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", re.I)
EMAIL_RE = re.compile(r"^[a-z0-9._-]{1,64}@[a-z0-9.-]+\.[a-z]{2,63}$", re.I)

def get_domains() -> list[str]:
    domains=[]
    for part in os.getenv("ALLOWED_DOMAINS", "grabmail.io").split(","):
        domain=part.strip().lower().lstrip("@").rstrip(".")
        if DOMAIN_RE.fullmatch(domain) and domain not in domains:
            domains.append(domain)
    return domains or ["grabmail.io"]

class GrabMailClient:
    def __init__(self):
        self.session: aiohttp.ClientSession | None = None
        self.locks: dict[str, asyncio.Lock] = {}
        self.global_lock = asyncio.Lock()
        self.global_last = 0.0
        self.request_day = None
        self.requests_today = 0

    async def start(self, app: web.Application):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        app["grabmail"] = self

    async def stop(self, app: web.Application):
        if self.session and not self.session.closed:
            await self.session.close()

    async def request(self, method: str, path: str, address: str):
        if not self.session:
            raise web.HTTPServiceUnavailable(text="Mail service is starting")
        key=address.lower()
        if len(self.locks) > 1000:
            self.locks = {name: item for name, item in self.locks.items() if item.locked()}
        lock=self.locks.setdefault(key,asyncio.Lock())
        async with lock:
            loop=asyncio.get_running_loop()
            day=datetime.now(timezone.utc).date()
            if day != self.request_day:
                self.request_day,self.requests_today=day,0
            if self.requests_today >= 700:
                raise web.HTTPTooManyRequests(text="This web service reached its daily GrabMail request budget. Please try again tomorrow.")
            async with self.global_lock:
                delay=1.05-(loop.time()-self.global_last)
                if delay>0:
                    await asyncio.sleep(delay)
                self.global_last=loop.time()
                self.requests_today+=1
            try:
                async with self.session.request(method,BASE_URL+path) as response:
                    if response.status == 429:
                        raise web.HTTPTooManyRequests(text="GrabMail rate limit reached. Please wait and retry.",headers={"Retry-After":response.headers.get("Retry-After","60")})
                    if response.status == 400:
                        raise web.HTTPBadRequest(text="GrabMail rejected this address or request.")
                    if response.status == 404:
                        try: body=await response.json(content_type=None)
                        except Exception: body={}
                        if "unknown_domain" in str(body).lower():
                            raise web.HTTPNotFound(text="Unknown domain. Verify the domain's MX points to smtp.grabmail.io with priority 10.")
                        raise web.HTTPNotFound(text="Mailbox or message not found; it may have expired or been deleted.")
                    if response.status >= 400:
                        raise web.HTTPBadGateway(text=f"GrabMail returned HTTP {response.status}.")
                    if method == "DELETE" and response.content_length == 0:
                        return {"ok": True}
                    try: return await response.json(content_type=None)
                    except Exception as exc: raise web.HTTPBadGateway(text="GrabMail returned an invalid response.") from exc
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                log.warning("GrabMail request failed: %s",type(exc).__name__)
                raise web.HTTPBadGateway(text="GrabMail is temporarily unreachable. Please retry.") from exc

def validate_address(raw: str) -> str:
    address=raw.strip()
    if not EMAIL_RE.fullmatch(address) or ".." in address.split("@",1)[0]:
        raise web.HTTPBadRequest(text="Enter a valid email address.")
    if address.rsplit("@",1)[1].lower() not in get_domains():
        raise web.HTTPBadRequest(text="That domain is not enabled here.")
    return address

async def api_index(request: web.Request):
    base=public_base(request)
    return web.json_response({
        "name": "Bluebox Temporary Mail API",
        "base_url": base,
        "docs": base + "/api/docs",
        "openapi": base + "/api/openapi.json",
        "endpoints": {
            "health": "GET /health",
            "config": "GET /api/config",
            "mailbox": "GET /api/mailbox?address={email}",
            "message": "GET /api/message/{message_id}?mailbox={email}",
            "delete_message": "DELETE /api/message/{message_id}?mailbox={email}",
        },
        "authentication": "none; mailboxes are accessible to anyone who knows the exact address",
    })

async def openapi_spec(request: web.Request):
    try:
        spec=json.loads(API_SPEC.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.exception("Could not load OpenAPI specification")
        raise web.HTTPServiceUnavailable(text="API specification is temporarily unavailable") from exc
    spec["servers"]=[{"url": public_base(request), "description": "This Bluebox deployment"}]
    return web.json_response(spec)

async def api_docs(request: web.Request):
    try:
        content=API_DOCS.read_text(encoding="utf-8")
    except OSError as exc:
        log.exception("Could not load API documentation")
        raise web.HTTPServiceUnavailable(text="API documentation is temporarily unavailable") from exc
    return web.Response(text=content, content_type="text/markdown", charset="utf-8")

async def config(request: web.Request):
    return web.json_response({"domains":get_domains()})

async def mailbox(request: web.Request):
    address=validate_address(request.query.get("address",""))
    client: GrabMailClient=request.app["grabmail"]
    payload=await client.request("GET","mailbox?"+urlencode({"address":address}),address)
    return web.json_response(payload)

async def message(request: web.Request):
    address=validate_address(request.query.get("mailbox",""))
    message_id=request.match_info.get("message_id","")
    if not message_id:
        raise web.HTTPBadRequest(text="Message ID cannot be empty.")
    client: GrabMailClient=request.app["grabmail"]
    path="message/"+quote(message_id,safe="")+"?"+urlencode({"mailbox":address})
    if request.method == "DELETE":
        payload=await client.request("DELETE",path,address)
        return web.json_response(payload if isinstance(payload,(dict,list)) else {"ok":True})
    payload=await client.request("GET",path,address)
    return web.json_response(payload)

async def health(request: web.Request):
    return web.json_response({"status":"ok"})

def public_base(request: web.Request) -> str:
    configured=os.getenv("PUBLIC_SITE_URL", "").strip().rstrip("/")
    if configured.startswith(("https://", "http://")):
        return configured
    return f"{request.scheme}://{request.host}".rstrip("/")

async def index(request: web.Request):
    base=public_base(request)
    page=(STATIC/"index.html").read_text(encoding="utf-8")
    page=page.replace("{{CANONICAL_URL}}",html.escape(base+"/",quote=True))
    page=page.replace("{{OG_IMAGE_URL}}",html.escape(base+"/assets/bluebox-hero.jpg",quote=True))
    page=page.replace("{{SITE_URL_JSON}}",json.dumps(base+"/",ensure_ascii=False).replace("</","<\\/"))
    return web.Response(text=page,content_type="text/html",charset="utf-8")

async def robots(request: web.Request):
    base=public_base(request)
    body=f"""User-agent: *
Allow: /
Sitemap: {base}/sitemap.xml
"""
    return web.Response(text=body,content_type="text/plain")

async def sitemap(request: web.Request):
    loc=html.escape(public_base(request)+"/",quote=True)
    body=f'''<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{loc}</loc><changefreq>weekly</changefreq></url></urlset>'''
    return web.Response(text=body,content_type="application/xml",charset="utf-8")

def create_app():
    app=web.Application(client_max_size=64*1024)
    client=GrabMailClient()
    app.on_startup.append(client.start)
    app.on_cleanup.append(client.stop)
    app.router.add_get("/",index)
    app.router.add_get("/robots.txt",robots)
    app.router.add_get("/sitemap.xml",sitemap)
    app.router.add_get("/health",health)
    app.router.add_get("/api",api_index)
    app.router.add_get("/api/docs",api_docs)
    app.router.add_get("/api/openapi.json",openapi_spec)
    app.router.add_get("/api/config",config)
    app.router.add_get("/api/mailbox",mailbox)
    app.router.add_get("/api/message/{message_id:.*}",message)
    app.router.add_delete("/api/message/{message_id:.*}",message)
    app.router.add_static("/assets/",STATIC,show_index=False)
    return app

if __name__ == "__main__":
    web.run_app(create_app(),host="0.0.0.0",port=int(os.getenv("WEB_PORT","1112")))
