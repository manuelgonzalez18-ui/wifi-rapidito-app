"""Separate WhatsApp billing intake. Never register a bank payment from a receipt."""
import asyncio
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import unicodedata
from urllib.parse import urlparse

import httpx

PHONE = "1118845377970998"
WABA = "2136859483823540"
MAX_FILE = 5 * 1024 * 1024


def blocked(text):
    s = unicodedata.normalize("NFKD", text.lower()).encode("ascii","ignore").decode()
    s = " ".join(s.split())
    return bool(re.search(r"no exitos|no fue (?:aprobad|procesad|realizad)|no se pudo|en proceso|rechazad|pendiente|fallid|reversad|anulad|cancelad|procesando|no (se )?(realiz|aprob|complet|proces)|insuficiente|error", s))


def receipt(text):
    s = unicodedata.normalize("NFKD", text.lower()).encode("ascii","ignore").decode()
    s = " ".join(s.split())
    if blocked(text):
        return False
    # A BDV screenshot can lose accents and reference digits in OCR.
    # Missing or ambiguous fields are requested in chat.
    fields = ("fecha", "origen", "destino", "banco", "concepto", "identificaci")
    if ("comprobante" in s and "comercios" in s
            and re.search(r"\d[.,]\d\d\s*(?:bs|ves)\b", s)
            and sum(label in s for label in fields) >= 3):
        return True
    if 'tpago' in s and 'referencia' in s and 'bs' in s and 'exitos' in s:
        return True
    # Banesco Recibo and interbank Resultado screens can omit "pago movil".
    # Only classify for intake. Bank confirmation is still required.
    if (re.search(r"\b(?:recibo|resultado|operacion exitosa|comprobante|tpago|pago movil|pagomovil)\b",s)
            and re.search(r"\b(?:referencia|operacion|transaccion|tpago)\b[^0-9]{0,24}\d{6,20}\b",s)
            and re.search(r"\b(?:bs|ves|monto|importe)\b[^0-9]{0,24}\d[\d.,]*[.,]\d{2}\b",s)
            and (("origen" in s and "destino" in s)
                 or ("pagador" in s and "receptor" in s)
                 or ("emisor" in s and "receptor" in s)
                 or ("tpago" in s and "beneficiario" in s and "mercantil" in s))):
        return True
    return all(re.search(pattern, s) for pattern in (
        r"\bpago\s*movil(?:\s*bdv)?\b|transferencia|pago realizado|operacion exitosa|comprobante de pago",
        r"(?:ref(?:erencia)?\b|operacion\b|transaccion\b)[^0-9]{0,24}\d{6,20}\b",
        r"(?:\bbs\b|\bves\b|monto|importe)[^0-9]{0,15}\d|\d[.,]\d\d\s*(?:bs|ves)\b",
    ))


def read_media(blob, mime):
    if not blob or len(blob)>MAX_FILE:
        return ""
    if mime == "application/pdf" and blob.startswith(b"%PDF-"):
        args = ["pdftotext","-f","1","-l","1","-","-"]
    elif ((mime == "image/png" and blob.startswith(b"\x89PNG\r\n\x1a\n")) or
          (mime == "image/jpeg" and blob.startswith(b"\xff\xd8\xff"))):
        args = ["tesseract","stdin","stdout","-l","eng","--psm","6"]
    else:
        return ""
    # No access to the bot environment in document readers.
    prefix = ["setpriv","--reuid=65534","--regid=65534","--clear-groups","--no-new-privs"] if os.getuid()==0 else []
    def run(command):
        try:
            p = subprocess.run([*prefix,"prlimit","--as=536870912","--cpu=10","--",*command],
                               cwd="/tmp",input=blob, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               env={"PATH":"/usr/bin:/bin","OMP_THREAD_LIMIT":"1"}, timeout=12)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return p.stdout[:32000].decode(errors="ignore") if p.returncode == 0 else ""
    text = run(args)
    if args[0]=="tesseract" and not blocked(text) and not receipt(text):
        sparse = run([*args[:-1],"11"])
        if blocked(sparse) or receipt(sparse):
            return sparse
    return text



def reserve(db, sender, mid, digest, now):
    with sqlite3.connect(db,timeout=5) as c:
        c.execute("CREATE TABLE IF NOT EXISTS claims(id TEXT PRIMARY KEY,ts INTEGER)")
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM claims WHERE ts < ?",(now-8*86400,))
        keys = ["msg:"+mid, "file:"+digest, "from:"+sender]
        if c.execute("SELECT 1 FROM claims WHERE id IN (?,?) OR (id=? AND ts>?)",
                     (*keys, now-86400)).fetchone():
            return False
        c.executemany("INSERT OR REPLACE INTO claims VALUES (?,?)",[(k,now) for k in keys])
        return True


class Billing:
    def __init__(self, secret, token, version, db):
        if not re.fullmatch(r"v\d+\.\d+",version) or not token or not secret:
            raise ValueError("Missing channel settings")
        self.secret, self.token, self.db = secret, token, db
        self.base = "https://graph.facebook.com/"+version+"/"
        self.lock = asyncio.Semaphore(2)
        self.tasks = set()
        self.pending = {}

    async def image_help(self,sender,now,uncertain=False):
        if __package__:
            from .rapidito_reply import send_notice
        else:
            from rapidito_reply import send_notice
        key=hmac.digest(self.secret,sender.encode(),"sha256").hex()
        if uncertain:
            message = ("Gracias por enviarnos el archivo. No pudimos confirmar el estado de la operación. "
                       "Si el banco la muestra como pendiente, espera el resultado antes de volver a pagar. "
                       "Si ya se completó, indícanoslo por aquí para revisarla.")
        else:
            message = ("¡Gracias por enviarnos el archivo! 👋 No pudimos leerlo automáticamente. "
                       "Si es un comprobante, indícanos el nombre del titular y el teléfono de origen del Pago Móvil "
                       "si aún no los has enviado. No hace falta repetir los datos ni volver a pagar.")
        await send_notice(self,sender,"media:"+key,now,message)

    async def process(self, msg, client):
        kind = msg.get("type")
        if kind == "text":
            if __package__:
                from .rapidito_reply import handle
            else:
                from rapidito_reply import handle
            return await handle(self, msg)
        if kind not in ("image","document"):
            return
        item = msg.get(kind) or {}
        mid, sender, media = msg.get("id",""), msg.get("from",""), item.get("id","")
        now = int(time.time())
        if (not re.fullmatch("[0-9]{8,15}",sender) or not mid or not media.isdigit()
                or not -60 <= now-int(msg.get("timestamp",0)) <= 3600):
            return
        meta = (await client.get(self.base+media,params={"phone_number_id":PHONE})).raise_for_status().json()
        url, mime = meta.get("url",""), meta.get("mime_type")
        if (urlparse(url).scheme!="https" or urlparse(url).netloc!="lookaside.fbsbx.com"
                or mime not in ("image/jpeg","image/png","application/pdf")
                or int(meta.get("file_size",0))>MAX_FILE):
            return await self.image_help(sender,now)
        buf = bytearray()
        async with client.stream("GET",url) as r:
            r.raise_for_status()
            async for chunk in r.aiter_bytes():
                if len(buf)+len(chunk)>MAX_FILE:
                    return await self.image_help(sender,now)
                buf.extend(chunk)
        digest = hashlib.sha256(buf).hexdigest()
        if meta.get("sha256") not in (digest,base64.b64encode(bytes.fromhex(digest)).decode()):
            return
        text = await asyncio.to_thread(read_media,bytes(buf),mime)
        caption = item.get("caption") or ""
        if blocked(text) or blocked(re.sub(r"\bcancelad[oa]\b(?! por el banco)", "", caption, flags=re.I)) or re.search(r"no pas[oó]",caption,re.I):
            return await self.image_help(sender,now,uncertain=True)
        if not receipt(text):
            return await self.image_help(sender,now)
        await self.capture(msg,text,digest,client)

    async def capture(self,msg,text,digest,client):
        if __package__:
            from . import rapidito_reply as reply
        else:
            import rapidito_reply as reply
        sender,stamp=msg['from'],int(msg['timestamp'])
        def key(value):
            return hmac.digest(self.secret,value.encode(),"sha256").hex()
        if not await asyncio.to_thread(reserve,self.db,key(sender),key(msg['id']),digest,stamp):
            return
        day=reply.datetime.fromtimestamp(stamp,reply.CARACAS).date()
        hints=reply.read_fields(text,day)
        await asyncio.to_thread(reply.collect,self.db,key(sender),hints,int(time.time()),stamp,True)
        caption=msg[msg['type']].get('caption','')
        body,promo=reply.promotion_lines(caption)
        if reply.parse(body,day) or reply.short_reply(body,day) or (promo is not None and not body.strip()):
            return await reply.handle(self,dict(msg,type='text',text={'body':caption}))
        result = await client.post(self.base+PHONE+"/messages",json={
            "messaging_product":"whatsapp","to":sender,"type":"text","text":{"body":reply.prompt(hints)}})
        result.raise_for_status()
        print("COBROS request accepted",flush=True)

    async def worker(self, msg):
        async with self.lock:
            try:
                async with httpx.AsyncClient(headers={"Authorization":"Bearer "+self.token},
                                             timeout=15,follow_redirects=False) as client:
                    await self.process(msg,client)
            except Exception as e:
                print("COBROS manual review",type(e).__name__,flush=True)

    def submit(self,msg):
        sender=msg.get('from','')
        previous=self.pending.get(sender)
        async def ordered():
            try:
                if previous is not None:
                    await previous
                await self.worker(msg)
            finally:
                if self.pending.get(sender) is asyncio.current_task():
                    self.pending.pop(sender,None)
        task = asyncio.create_task(ordered())
        self.pending[sender]=task
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)


def route(app,billing,primary,primary_waba):
    if not primary or primary==PHONE or not primary_waba or primary_waba==WABA:
        raise ValueError("Ambiguous primary channel")
    async def wrapper(scope,receive,send):
        if scope["type"]!="http" or scope.get("method")!="POST" or scope["path"].rstrip("/") not in ("/webhook","/webhook-whatsapp"):
            return await app(scope,receive,send)
        async def reply(code):
            await send({"type":"http.response.start","status":code,"headers":[(b"x-rapidito-routing",b"billing-v1")]})
            await send({"type":"http.response.body","body":b"ok" if code==200 else b""})
        data = bytearray()
        while True:
            part = await receive()
            if part["type"]=="http.disconnect":
                return
            data.extend(part.get("body",b""))
            if len(data)>2097152:
                return await reply(413)
            if not part.get("more_body"):
                break
        sig = dict(scope["headers"]).get(b"x-hub-signature-256",b"")
        if not hmac.compare_digest(sig,b"sha256="+hmac.new(billing.secret,data,"sha256").hexdigest().encode()):
            return await reply(403)
        try:
            payload = json.loads(data)
            if payload.get("object")!="whatsapp_business_account":
                return await reply(400)
            regular, incoming = [], []
            for entry in payload["entry"]:
                if entry.get("id")==primary_waba:
                    if all(c.get("value",{}).get("metadata",{}).get("phone_number_id",primary)==primary for c in entry["changes"]):
                        regular.append(entry)
                elif entry.get("id")==WABA:
                    for change in entry["changes"]:
                        v = change.get("value",{})
                        if change.get("field")=="messages" and v.get("metadata",{}).get("phone_number_id")==PHONE:
                            incoming.extend(m for m in v.get("messages",[]) if m.get("type") in ("document","image","text"))
        except (ValueError,KeyError,TypeError,AttributeError):
            return await reply(400)
        if len(incoming)+len(billing.tasks)>50:
            return await reply(503)
        for msg in incoming:
            billing.submit(msg)
        if not regular:
            return await reply(200)
        if regular != payload["entry"]:
            # Do not pass any billing records to the original menu.
            data = json.dumps(dict(payload,entry=regular)).encode()
            headers = [(k,v) for k,v in scope["headers"] if k not in (b"content-length",b"x-hub-signature-256")]
            headers.extend([(b"content-length",str(len(data)).encode()),
                            (b"x-hub-signature-256",b"sha256="+hmac.new(billing.secret,data,"sha256").hexdigest().encode())])
            scope = dict(scope,headers=headers)
        delivered = False
        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type":"http.request","body":bytes(data),"more_body":False}
        return await app(scope,replay,send)
    return wrapper


def install(app):
    directory = Path("/var/lib/rapidito-cobros")
    billing = Billing((directory/"app-secret").read_bytes().strip(),os.environ["META_ACCESS_TOKEN"],
                      os.getenv("META_GRAPH_VERSION","v23.0"),directory/"claims.db")
    return route(app,billing,os.environ["META_PHONE_NUMBER_ID"],os.environ["META_WABA_ID"])
