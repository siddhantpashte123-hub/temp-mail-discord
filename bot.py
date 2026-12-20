from __future__ import annotations

import asyncio
import html
import logging
import os
import random
import re
import string
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, urlencode, urljoin

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tempmail")
BASE = "https://grabmail.io/api/v1/"
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", re.I)
EMAIL_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}$")

def load_domains() -> list[str]:
    raw = os.getenv("ALLOWED_DOMAINS", "grabmail.io")
    result = []
    for item in raw.split(","):
        domain = item.strip().lower().lstrip("@").rstrip(".")
        if DOMAIN_RE.fullmatch(domain) and domain not in result:
            result.append(domain)
        elif domain:
            log.warning("Ignoring invalid ALLOWED_DOMAINS entry: %s", domain)
    return result or ["grabmail.io"]

DOMAINS = load_domains()
BRAND_NAME = "BLUEBOX  •  TEMP MAIL"
BRAND_URL = "https://mail.bluex.bond/"
BRAND_IMAGE_URL = "https://mail.bluex.bond/assets/bluebox-hero.jpg"
BRAND_COLOR = 0x2878F0


def brand_embed(title: str, description: str | None = None, *, color: int = BRAND_COLOR) -> discord.Embed:
    """Build a consistently branded embed for the Bluebox Discord bot."""
    embed = discord.Embed(title=title, description=description, color=color)
    embed.set_author(name=BRAND_NAME, url=BRAND_URL)
    embed.set_footer(text="Keyless inbox · Anyone with the address can read it · Expires after 5 days")
    return embed


class GrabMailError(Exception): pass
class InvalidAddressError(GrabMailError): pass
class NotFoundError(GrabMailError):
    def __init__(self, message="Not found", unknown_domain=False):
        super().__init__(message); self.unknown_domain = unknown_domain
class RateLimitError(GrabMailError):
    def __init__(self, message, wait=60, daily=False):
        super().__init__(message); self.wait = wait; self.daily = daily
class NetworkError(GrabMailError): pass

class UserCooldown:
    def __init__(self): self.entries: dict[int, float] = {}
    def check(self, user_id: int) -> float:
        now = time.monotonic()
        if len(self.entries) > 2000:
            self.entries = {k: v for k, v in self.entries.items() if now - v < 60}
        last = self.entries.get(user_id, 0)
        if now - last < 3: return 3 - (now - last)
        self.entries[user_id] = now
        return 0

class MailAPI:
    def __init__(self):
        self.session: aiohttp.ClientSession | None = None
        self.locks: dict[str, tuple[asyncio.Lock, float]] = {}
        self.last: dict[str, float] = {}
    async def open(self):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
    async def close(self):
        if self.session and not self.session.closed: await self.session.close()
    async def request(self, method: str, path: str, address: str, **kwargs):
        if not self.session: raise NetworkError("API session unavailable")
        key = address.lower()
        now = time.monotonic()
        if len(self.locks) > 1500:
            self.locks = {k: v for k, v in self.locks.items() if v[0].locked() or now-v[1] < 300}
        lock, _ = self.locks.setdefault(key, (asyncio.Lock(), now))
        async with lock:
            wait = 1.05 - (time.monotonic() - self.last.get(key, 0))
            if wait > 0: await asyncio.sleep(wait)
            self.last[key] = time.monotonic()
            try:
                async with self.session.request(method, urljoin(BASE, path), **kwargs) as resp:
                    log.debug("GrabMail remaining=%s daily=%s", resp.headers.get("X-RateLimit-Remaining"), resp.headers.get("X-RateLimit-Daily-Remaining"))
                    if resp.status == 429:
                        value = resp.headers.get("Retry-After", "60")
                        try: seconds = max(1, int(float(value)))
                        except ValueError:
                            try: seconds = max(1, int((parsedate_to_datetime(value).astimezone(timezone.utc)-datetime.now(timezone.utc)).total_seconds()))
                            except Exception: seconds = 60
                        body = await resp.json(content_type=None)
                        daily = "daily" in str(body).lower() or "daily_limit" in str(body).lower()
                        raise RateLimitError("Daily limit reached" if daily else "Rate limited", seconds, daily)
                    if resp.status == 400: raise InvalidAddressError("Invalid email address or request")
                    if resp.status == 404:
                        body = await resp.json(content_type=None)
                        raise NotFoundError(str(body.get("message", "Message/mailbox not found")), "unknown_domain" in str(body).lower())
                    if resp.status >= 400: raise GrabMailError(f"GrabMail returned HTTP {resp.status}")
                    return await resp.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError) as e: raise NetworkError("GrabMail is temporarily unreachable") from e
    async def mailbox(self, address): return await self.request("GET", "mailbox?"+urlencode({"address": address}), address)
    async def message(self, address, mid): return await self.request("GET", "message/"+quote(mid, safe="")+"?"+urlencode({"mailbox":address}), address)
    async def delete(self, address, mid): return await self.request("DELETE", "message/"+quote(mid, safe="")+"?"+urlencode({"mailbox":address}), address)

class AlertManager:
    """Opt-in mailbox watcher, globally paced to stay well below the daily API cap."""
    POLL_SECONDS = 90
    DAILY_BUDGET = 900

    def __init__(self):
        self.watchers: dict[str, dict[int, set[str]]] = {}
        self.ready: set[tuple[str, int]] = set()
        self.cursor = 0
        self.day = datetime.now(timezone.utc).date()
        self.used_today = 0

    def watch(self, owner_id: int, address: str, message_ids: set[str]):
        key = address.lower()
        self.watchers.setdefault(key, {})[owner_id] = set(message_ids)
        self.ready.add((key, owner_id))

    def unwatch(self, owner_id: int, address: str):
        key = address.lower()
        owners = self.watchers.get(key)
        if owners:
            owners.pop(owner_id, None)
            self.ready.discard((key, owner_id))
            if not owners:
                self.watchers.pop(key, None)

    def is_watching(self, owner_id: int, address: str) -> bool:
        return owner_id in self.watchers.get(address.lower(), {})

    async def poll_once(self, client):
        today = datetime.now(timezone.utc).date()
        if today != self.day:
            self.day, self.used_today = today, 0
        if not self.watchers or self.used_today >= self.DAILY_BUDGET:
            return
        keys = list(self.watchers)
        self.cursor %= len(keys)
        address = keys[self.cursor]
        self.cursor += 1
        owners = self.watchers.get(address, {})
        if not owners:
            return
        self.used_today += 1
        try:
            result = await api.mailbox(address)
        except GrabMailError as exc:
            if isinstance(exc, RateLimitError) and exc.daily:
                self.used_today = self.DAILY_BUDGET
            log.info("DM alert check failed (%s)", type(exc).__name__)
            return
        messages = result.get("messages") or []
        current = {str(m.get("id", "")) for m in messages if m.get("id") is not None}
        for owner_id, known in list(owners.items()):
            if (address, owner_id) not in self.ready:
                owners[owner_id] = current
                self.ready.add((address, owner_id))
                continue
            arrived = [m for m in messages if str(m.get("id", "")) not in known]
            owners[owner_id].update(current)
            for mail in arrived[:5]:
                try:
                    user = client.get_user(owner_id) or await client.fetch_user(owner_id)
                    embed = brand_embed("New message received", f"**{str(mail.get('subject') or '(no subject)')[:180]}**")
                    embed.add_field(name="FROM", value=str(mail.get("from") or "Unknown")[:1024], inline=True)
                    embed.add_field(name="INBOX", value=f"`{address}`", inline=True)
                    await user.send(embed=embed)
                except (discord.Forbidden, discord.HTTPException):
                    log.info("Could not DM user %s; disabling alert", owner_id)
                    self.unwatch(owner_id, address)


alerts = AlertManager()

class TextParser(HTMLParser):
    DROP = {"script", "style", "head", "title", "noscript", "svg"}
    BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "section", "article"}
    def __init__(self): super().__init__(convert_charrefs=True); self.parts=[]; self.drop=0
    def handle_starttag(self, tag, attrs):
        if tag in self.DROP: self.drop += 1
        if not self.drop:
            if tag in self.BLOCK: self.parts.append("\n")
            if tag == "li": self.parts.append("• ")
            if tag == "a":
                href=dict(attrs).get("href", "")
                if href.startswith("http"): self.parts.append(" (")
                self._href = href
    def handle_endtag(self, tag):
        if tag in self.DROP and self.drop: self.drop -= 1
        if not self.drop:
            if tag == "a" and getattr(self,"_href", "").startswith("http"): self.parts.append(f" {self._href})")
            if tag in self.BLOCK: self.parts.append("\n")
    def handle_data(self, data):
        if not self.drop: self.parts.append(data)
    def text(self): return re.sub(r"\n{3,}", "\n\n", "".join(self.parts)).strip()

def html_to_text(value: str) -> str:
    parser=TextParser()
    try: parser.feed(value or ""); return parser.text()
    except Exception: return html.unescape(re.sub(r"<[^>]+>", " ", value or ""))

def validate_email(value: str) -> str:
    value=value.strip()
    if not EMAIL_RE.fullmatch(value) or ".." in value.split("@",1)[0]: raise InvalidAddressError("Please enter a valid email address.")
    if value.rsplit("@",1)[1].lower() not in DOMAINS: raise InvalidAddressError("That domain is not enabled for this bot.")
    return value

def clean_prefix(value: str) -> str:
    result=re.sub(r"[^a-z0-9._-]", "", value.lower())
    result=re.sub(r"\.{2,}", ".", result).strip("._-")[:64].strip("._-")
    if not result: raise InvalidAddressError("Enter a prefix containing letters or numbers.")
    return result

def random_email(domain): return "".join(random.choices(string.ascii_lowercase+string.digits,k=8))+"@"+domain

def message_text(m): return f"{m.get('subject') or '(no subject)'}\nFrom: {m.get('from') or 'Unknown'}\nID: `{str(m.get('id',''))[:100]}`"
def inbox_embed(address, data):
    msgs=data.get("messages") or []
    count=data.get("count",len(msgs))
    e=brand_embed(
        "Your inbox",
        f"**Address**\n```{address}```\n**{count}** message{'s' if count != 1 else ''} · choose a message below to read.",
        color=BRAND_COLOR if msgs else 0x586174,
    )
    e.timestamp=datetime.now(timezone.utc)
    if not msgs:
        e.add_field(name="ALL QUIET",value="No messages yet. Check again in a little while.",inline=False)
        if data.get("alias"):
            e.add_field(name="DELIVERY ALIAS",value=f"`{str(data['alias'])[:200]}`",inline=False)
    else:
        for m in msgs[:5]:
            try: ts=int(datetime.fromisoformat(str(m.get("date","")).replace("Z","+00:00")).timestamp())
            except Exception: ts=0
            sender=str(m.get("from") or "Unknown")[:140]
            subject=str(m.get("subject") or "(no subject)")[:180]
            badge="🟦 NEW" if not m.get("seen",False) else "✉️ MESSAGE"
            date=f"<t:{ts}:R>" if ts else "Date unavailable"
            attachments=len(m.get("attachments") or [])
            e.add_field(name=f"{badge}  ·  {subject}",value=f"**From** {sender}\n**Received** {date}  ·  **Attachments** {attachments}\n`ID {str(m.get('id',''))[:54]}`",inline=False)
    e.set_thumbnail(url=BRAND_IMAGE_URL)
    return e

def otp_codes(subject, body):
    keywords=r"(?:otp|code|pin|passcode|token|verification|verify|security code|login code|sign[- ]in code|2fa|mfa|one[- ]time)"
    found=[]
    for text in (subject or "", body or ""):
        patterns=[rf"{keywords}[^\d\n]{{0,35}}(?<!\d)(\d{{4,8}})(?!\d)",rf"(?<!\d)(\d{{4,8}})(?!\d)[^\d\n]{{0,25}}{keywords}"]
        for pat in patterns:
            for code in re.findall(pat,text,re.I):
                if code not in found and not (1990<=int(code)<=2035): found.append(code)
    if not found and re.search(keywords, (subject or "")+" "+(body or ""), re.I):
        for code in re.findall(r"(?<![\d/:.])\d{4,8}(?!\d)", body or ""):
            if not 1990<=int(code)<=2035 and code not in found: found.append(code)
    return found[:3]

def message_embed(data):
    subject=str(data.get("subject") or "(no subject)")[:256]
    body=str(data.get("text") or "")
    if not body.strip(): body=html_to_text(str(data.get("html") or ""))
    e=brand_embed(subject)
    e.add_field(name="FROM",value=str(data.get("from") or "Unknown")[:1024],inline=True)
    e.add_field(name="TO",value=str(data.get("to") or "Unknown")[:1024],inline=True)
    codes=otp_codes(subject,body)
    if codes:
        e.add_field(name="VERIFICATION CODE",value="  ·  ".join(f"`{c}`" for c in codes),inline=False)
    clean_body=body.strip() or "*(No text content)*"
    e.description=clean_body[:3900]
    raw_date=data.get("date") or data.get("received_at")
    if raw_date:
        try: e.timestamp=datetime.fromisoformat(str(raw_date).replace("Z","+00:00"))
        except (TypeError, ValueError): pass
    for att in (data.get("attachments") or [])[:10]:
        if isinstance(att,str): att={"url":att}
        aid=str(att.get("id", "")); link=att.get("url") or att.get("download_url") or att.get("href")
        if link: link=urljoin("https://grabmail.io",str(link))
        elif aid: link=BASE+"attachment/"+quote(aid,safe="")+"?"+urlencode({"mailbox":data.get("to","")})
        if link:
            size=att.get("size"); mime=att.get("content_type") or att.get("mime_type")
            detail=" · ".join(x for x in ([f"{int(size)/1024:.1f} KB" if str(size).isdigit() else "",str(mime) if mime else ""]) if x)
            e.add_field(name="ATTACHMENT",value=f"[{str(att.get('filename') or att.get('name') or 'Download')[:150]}]({link})"+(f" · {detail}" if detail else ""),inline=False)
    e.set_thumbnail(url=BRAND_IMAGE_URL)
    return e

api=MailAPI(); cooldown=UserCooldown()
class SafeView(discord.ui.View):
    def __init__(self, owner_id, timeout=840): super().__init__(timeout=timeout); self.owner_id=owner_id; self.message=None
    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This private control belongs to someone else.",ephemeral=True); return False
        return True
    async def on_timeout(self):
        for item in self.children:
            if hasattr(item,"disabled"): item.disabled=True
        try:
            if self.message: await self.message.edit(view=self)
        except (discord.NotFound, discord.HTTPException): pass

async def api_error(interaction, exc):
    if isinstance(exc, RateLimitError):
        message=f"Daily request limit reached; resets at 00:00 UTC." if exc.daily else f"Please wait about {exc.wait} seconds before trying again."
    elif isinstance(exc, NotFoundError): message="Unknown domain: verify its MX points to `smtp.grabmail.io` with priority `10`." if exc.unknown_domain else "Mailbox or message not found; it may have expired or been deleted."
    elif isinstance(exc, InvalidAddressError): message=str(exc)
    elif isinstance(exc, NetworkError): message="GrabMail could not be reached. Please retry shortly."
    else: message="GrabMail returned an unexpected error. Please retry shortly."
    try:
        if interaction.response.is_done(): await interaction.followup.send(message,ephemeral=True)
        else: await interaction.response.send_message(message,ephemeral=True)
    except discord.HTTPException: pass

class MessageSelect(discord.ui.Select):
    def __init__(self, messages):
        self.ids={str(i):str(m.get("id","")) for i,m in enumerate(messages[:5])}
        opts=[]
        for i,m in enumerate(messages[:5]):
            label=("🔵 " if not m.get("seen",False) else "✉️ ")+str(m.get("subject") or "(no subject)")
            desc=f"{m.get('from','Unknown')} · {len(m.get('attachments') or [])} attachment(s)"
            opts.append(discord.SelectOption(label=label[:100],description=desc[:100],value=str(i)))
        super().__init__(placeholder="Choose a message to read…",options=opts,row=0)
    async def callback(self, interaction):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            data=await api.message(self.view.address,self.ids[self.values[0]])
            read_view=ReadView(interaction.user.id,self.view.address,self.ids[self.values[0]])
            sent=await interaction.followup.send(embed=message_embed(data),view=read_view,ephemeral=True,wait=True)
            read_view.message=sent
        except GrabMailError as ex: await api_error(interaction,ex)

class AlertToggle(discord.ui.Button):
    def __init__(self, address, row=2):
        self.address = address
        super().__init__(label="DM alerts", emoji="🔔", style=discord.ButtonStyle.secondary, row=row)

    async def callback(self, interaction: discord.Interaction):
        owner = interaction.user.id
        if alerts.is_watching(owner, self.address):
            alerts.unwatch(owner, self.address)
            self.label, self.emoji, self.style = "DM alerts off", "🔕", discord.ButtonStyle.secondary
        else:
            await interaction.response.defer()
            try:
                data = await api.mailbox(self.address)
                ids = {str(m.get("id")) for m in data.get("messages", []) if m.get("id") is not None}
                alerts.watch(owner, self.address, ids)
                self.label, self.emoji, self.style = "DM alerts on", "🔔", discord.ButtonStyle.success
                await interaction.edit_original_response(view=self.view)
                await interaction.followup.send("🔔 Mail alerts enabled. New messages will be sent to your DMs. Checks run about every 90 seconds while the bot is online.", ephemeral=True)
                return
            except GrabMailError as exc:
                await api_error(interaction, exc)
                return
        if not interaction.response.is_done():
            await interaction.response.defer()
        await interaction.edit_original_response(view=self.view)
        await interaction.followup.send("DM mail alerts disabled." if not alerts.is_watching(owner, self.address) else "DM mail alerts enabled.", ephemeral=True)


class InboxView(SafeView):
    def __init__(self,owner_id,address,data):
        super().__init__(owner_id); self.address=address; self.data=data
        msgs=(data.get("messages") or [])[:5]
        if msgs:self.add_item(MessageSelect(msgs))
        alert_button=AlertToggle(address)
        if alerts.is_watching(owner_id,address): alert_button.label,alert_button.emoji,alert_button.style="DM alerts on","🔔",discord.ButtonStyle.success
        self.add_item(alert_button)
    @discord.ui.button(label="Refresh",emoji="🔄",style=discord.ButtonStyle.primary,row=1)
    async def refresh(self,interaction,button):
        await interaction.response.defer()
        try:
            data=await api.mailbox(self.address); view=InboxView(self.owner_id,self.address,data); view.message=interaction.message
            await interaction.edit_original_response(embed=inbox_embed(self.address,data),view=view)
        except GrabMailError as ex: await api_error(interaction,ex)

class ReadView(SafeView):
    def __init__(self,owner_id,address,mid):super().__init__(owner_id);self.address=address;self.mid=mid
    @discord.ui.button(label="Delete Message",emoji="🗑️",style=discord.ButtonStyle.danger)
    async def delete(self,interaction,button):
        await interaction.response.defer()
        try:
            await api.delete(self.address,self.mid)
            button.disabled=True
            await interaction.edit_original_response(embed=brand_embed("Message deleted", "The message was removed from this inbox.", color=0x2EAD72),view=self)
        except NotFoundError:
            button.disabled=True
            await interaction.edit_original_response(embed=brand_embed("Message unavailable", "It may have already been deleted or expired.", color=0xD9534F),view=self)
        except GrabMailError as ex: await api_error(interaction,ex)

class CustomEmailModal(discord.ui.Modal,title="Custom / Switch mailbox"):
    email=discord.ui.TextInput(label="Email or prefix",placeholder="name or name@grabmail.io",max_length=320)
    domain=discord.ui.TextInput(label="Domain (optional)",placeholder="grabmail.io",required=False,max_length=253)
    def __init__(self,view):super().__init__();self.dashboard=view
    async def on_submit(self,interaction):
        raw=str(self.email.value).strip()
        try:
            address=validate_email(raw) if "@" in raw else clean_prefix(raw)+"@"+(str(self.domain.value).strip().lower().lstrip("@").rstrip(".") or self.dashboard.domain)
            address=validate_email(address)
            self.dashboard.address=address;self.dashboard.domain=address.rsplit("@",1)[1]
            await interaction.response.defer(ephemeral=True,thinking=True)
            data=await api.mailbox(address);self.dashboard.data=data
            if self.dashboard.message:
                updated=DashboardView(interaction.user.id,address,data)
                updated.message=self.dashboard.message
                await self.dashboard.message.edit(embed=dashboard_embed(address,data),view=updated)
                self.dashboard=updated
            await interaction.followup.send("Mailbox switched successfully.",ephemeral=True)
        except GrabMailError as ex:await api_error(interaction,ex)

class ReadMessageModal(discord.ui.Modal,title="Read message by ID"):
    address=discord.ui.TextInput(label="Mailbox address",max_length=320)
    mid=discord.ui.TextInput(label="Message ID",max_length=500)
    def __init__(self,address):super().__init__();self.address.default=address
    async def on_submit(self,interaction):
        try:
            address=validate_email(str(self.address.value));mid=str(self.mid.value).strip()
            if not mid:raise InvalidAddressError("Message ID cannot be empty.")
            await interaction.response.defer(ephemeral=True,thinking=True)
            data=await api.message(address,mid)
            await interaction.followup.send(embed=message_embed(data),view=ReadView(interaction.user.id,address,mid),ephemeral=True)
        except GrabMailError as ex:await api_error(interaction,ex)

def dashboard_embed(address, data=None):
    data=data or {}
    count=data.get("count",len(data.get("messages") or []))
    embed=brand_embed(
        "Temporary inbox",
        "Your disposable address is ready. Use it for a short-lived signup, then check for incoming mail.",
    )
    embed.add_field(name="YOUR ADDRESS",value=f"```{address}```",inline=False)
    embed.add_field(name="DOMAIN",value=f"`{address.rsplit('@',1)[1]}`",inline=True)
    embed.add_field(name="MESSAGES",value=f"`{count}`",inline=True)
    embed.add_field(name="RETENTION",value="Up to 5 days",inline=True)
    embed.set_thumbnail(url=BRAND_IMAGE_URL)
    return embed

class DashboardView(SafeView):
    def __init__(self,owner_id,address,data=None):
        super().__init__(owner_id);self.address=address;self.domain=address.rsplit("@",1)[1];self.data=data or {}
        msgs=(self.data.get("messages") or [])[:5]
        if msgs:self.add_item(MessageSelect(msgs))
        alert_button=AlertToggle(address)
        if alerts.is_watching(owner_id,address): alert_button.label,alert_button.emoji,alert_button.style="DM alerts on","🔔",discord.ButtonStyle.success
        self.add_item(alert_button)
    @discord.ui.button(label="Check Inbox",emoji="🔄",style=discord.ButtonStyle.primary,row=1)
    async def check(self,interaction,button):
        await interaction.response.defer()
        try:
            self.data=await api.mailbox(self.address);view=DashboardView(self.owner_id,self.address,self.data);view.message=interaction.message
            await interaction.edit_original_response(embed=dashboard_embed(self.address,self.data),view=view)
        except GrabMailError as ex:await api_error(interaction,ex)
    @discord.ui.button(label="New Random",emoji="🎲",style=discord.ButtonStyle.secondary,row=1)
    async def random(self,interaction,button):
        await interaction.response.defer();self.address=random_email(self.domain);self.data={}
        view=DashboardView(self.owner_id,self.address);view.message=interaction.message
        await interaction.edit_original_response(embed=dashboard_embed(self.address),view=view)
    @discord.ui.button(label="Custom / Switch",emoji="✏️",style=discord.ButtonStyle.secondary,row=1)
    async def custom(self,interaction,button):await interaction.response.send_modal(CustomEmailModal(self))
    @discord.ui.button(label="Read by ID",emoji="📖",style=discord.ButtonStyle.secondary,row=1)
    async def readid(self,interaction,button):await interaction.response.send_modal(ReadMessageModal(self.address))

class NewMailView(SafeView):
    def __init__(self,owner_id,address):
        super().__init__(owner_id);self.address=address;self.domain=address.rsplit("@",1)[1]
        self.alert_toggle=AlertToggle(address,row=1)
        self.add_item(self.alert_toggle)
    @discord.ui.button(label="Check Inbox",emoji="🔄",style=discord.ButtonStyle.primary)
    async def check(self,interaction,button):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            data=await api.mailbox(self.address);view=InboxView(self.owner_id,self.address,data)
            await interaction.followup.send(embed=inbox_embed(self.address,data),view=view,ephemeral=True)
        except GrabMailError as ex:await api_error(interaction,ex)
    @discord.ui.button(label="Generate New",emoji="🎲",style=discord.ButtonStyle.secondary)
    async def new(self,interaction,button):
        await interaction.response.defer();self.address=random_email(self.domain)
        self.alert_toggle.address=self.address
        self.alert_toggle.label,self.alert_toggle.emoji,self.alert_toggle.style="DM alerts","🔔",discord.ButtonStyle.secondary
        await interaction.edit_original_response(embed=new_embed(self.address,"Random"),view=self)

def new_embed(address,kind):
    e=brand_embed(
        "Your temporary inbox is ready",
        "Use this address for a short-lived signup. Check your inbox for incoming messages.",
    )
    e.add_field(name="EMAIL ADDRESS",value=f"```{address}```",inline=False)
    e.add_field(name="TYPE",value=kind,inline=True)
    e.add_field(name="DOMAIN",value=f"`{address.rsplit('@',1)[1]}`",inline=True)
    e.set_image(url=BRAND_IMAGE_URL)
    return e

def domain_param():return app_commands.Choice

def register_domain_autocomplete(command):
    async def autocomplete(interaction,current):
        return [app_commands.Choice(name=d,value=d) for d in DOMAINS if current.lower() in d.lower()][:25]
    command.autocomplete("domain")(autocomplete)

class TempMailBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!",intents=discord.Intents.default())
        self.alert_task=None
    async def setup_hook(self):
        await api.open()
        self.alert_task=asyncio.create_task(self._alert_loop(),name="mail-dm-alerts")
        guild=os.getenv("SYNC_GUILD_ID","").strip()
        if guild:
            obj=discord.Object(id=int(guild));self.tree.copy_global_to(guild=obj);await self.tree.sync(guild=obj)
            # Keep global commands synced too so DM usage works while developing in a guild.
            await self.tree.sync()
        else:await self.tree.sync()
    async def _alert_loop(self):
        while not self.is_closed():
            await asyncio.sleep(AlertManager.POLL_SECONDS)
            try: await alerts.poll_once(self)
            except Exception: log.exception("Unexpected error in DM alert monitor")
    async def close(self):
        if self.alert_task:
            self.alert_task.cancel()
            try: await self.alert_task
            except asyncio.CancelledError: pass
        await api.close()
        await super().close()

bot=TempMailBot()

def install_commands():
    @bot.tree.command(name="tempmail",description="Open an interactive temporary mailbox dashboard")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.describe(email_or_prefix="Existing address or local-part prefix",domain="Mailbox domain")
    async def tempmail(interaction:discord.Interaction,email_or_prefix:str|None=None,domain:str|None=None):
        if w:=cooldown.check(interaction.user.id):return await interaction.response.send_message(f"Please wait {w:.1f}s.",ephemeral=True)
        try:
            selected=domain or DOMAINS[0]
            if selected not in DOMAINS:raise InvalidAddressError("Choose an enabled domain.")
            address=validate_email(email_or_prefix) if email_or_prefix and "@" in email_or_prefix else (clean_prefix(email_or_prefix)+"@"+selected if email_or_prefix else random_email(selected))
            await interaction.response.defer(ephemeral=True)
            data=await api.mailbox(address);view=DashboardView(interaction.user.id,address,data)
            msg=await interaction.followup.send(embed=dashboard_embed(address),view=view,ephemeral=True,wait=True);view.message=msg
        except GrabMailError as ex:await api_error(interaction,ex)
    register_domain_autocomplete(tempmail)

    @bot.tree.command(name="newmail",description="Generate a temporary email address")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.describe(custom_prefix="Optional custom local-part",domain="Mailbox domain")
    async def newmail(interaction:discord.Interaction,custom_prefix:str|None=None,domain:str|None=None):
        if w:=cooldown.check(interaction.user.id):return await interaction.response.send_message(f"Please wait {w:.1f}s.",ephemeral=True)
        try:
            selected=domain or DOMAINS[0]
            if selected not in DOMAINS:raise InvalidAddressError("Choose an enabled domain.")
            address=(clean_prefix(custom_prefix)+"@"+selected) if custom_prefix else random_email(selected)
            view=NewMailView(interaction.user.id,address)
            await interaction.response.send_message(embed=new_embed(address,"Custom" if custom_prefix else "Random"),view=view,ephemeral=True)
            view.message=await interaction.original_response()
        except GrabMailError as ex:await api_error(interaction,ex)
    register_domain_autocomplete(newmail)

    @bot.tree.command(name="inbox",description="View a temporary mailbox")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.allowed_installs(guilds=True, users=True)
    async def inbox(interaction:discord.Interaction,email:str):
        if w:=cooldown.check(interaction.user.id):return await interaction.response.send_message(f"Please wait {w:.1f}s.",ephemeral=True)
        try:
            address=validate_email(email);await interaction.response.defer(ephemeral=True,thinking=True)
            data=await api.mailbox(address);view=InboxView(interaction.user.id,address,data)
            msg=await interaction.followup.send(embed=inbox_embed(address,data),view=view,ephemeral=True,wait=True);view.message=msg
        except GrabMailError as ex:await api_error(interaction,ex)

    @bot.tree.command(name="read",description="Read a message by ID")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.allowed_installs(guilds=True, users=True)
    async def read(interaction:discord.Interaction,email:str,message_id:str):
        if w:=cooldown.check(interaction.user.id):return await interaction.response.send_message(f"Please wait {w:.1f}s.",ephemeral=True)
        try:
            address=validate_email(email)
            if not message_id.strip():raise InvalidAddressError("Message ID cannot be empty.")
            await interaction.response.defer(ephemeral=True,thinking=True)
            data=await api.message(address,message_id.strip());view=ReadView(interaction.user.id,address,message_id.strip())
            await interaction.followup.send(embed=message_embed(data),view=view,ephemeral=True)
        except GrabMailError as ex:await api_error(interaction,ex)

install_commands()

@bot.tree.error
async def on_app_command_error(interaction,error):
    log.exception("Application command failed",exc_info=error)
    try:
        if interaction.response.is_done():await interaction.followup.send("Something went wrong. Please try again.",ephemeral=True)
        else:await interaction.response.send_message("Something went wrong. Please try again.",ephemeral=True)
    except discord.HTTPException:pass

async def main():
    token=os.getenv("DISCORD_BOT_TOKEN","").strip()
    if not token:raise RuntimeError("DISCORD_BOT_TOKEN is missing. Run start.sh or configure .env.")
    async with bot:await bot.start(token)

if __name__=="__main__":asyncio.run(main())
