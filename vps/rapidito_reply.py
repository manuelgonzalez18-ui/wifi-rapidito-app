"""Process signed billing replies. Only a validated portal request may register payment."""
import asyncio
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import unicodedata

import httpx

URL = "https://www.wifirapidito.com/rapidito_whatsapp.php"
FIELDS = ("holder","date","bank","phone","amount","reference")
LABELS = ("nombre|titular","fecha","banco","telefono|numero de telefono|celular","monto|importe","referencia|numero de referencia|ref")
BANKS = {
    "venezuela":"0102","bdv":"0102","mercantil":"0105","provincial":"0108",
    "bbva":"0108","banesco":"0134","bancamiga":"0172","banplus":"0174",
    "bicentenario":"0175","bnc":"0191","exterior":"0115","bancaribe":"0114",
    "tesoro":"0163","plaza":"0138","sofitasa":"0137","activo":"0171",
    "caroni":"0128","bfc":"0151","banfanb":"0177","delsur":"0157",
}
def fold(s):
    return ''.join(c for c in unicodedata.normalize('NFD',s.lower()) if not unicodedata.combining(c))

MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()

def payment_date(value, today):
    s = ' '.join(fold(value).split())
    if s == 'hoy':
        return today.isoformat()
    match = re.fullmatch(r'(\d{1,2}) (?:de )?([a-z]+)(?: (?:de |del )?(\d{4}))?', s)
    if match:
        day, month, year = match.groups()
        month = 'septiembre' if month == 'setiembre' else month
        dt = datetime(int(year or today.year), MONTHS.index(month)+1, int(day)).date()
        if not year and dt != today:
            raise ValueError("ambiguous date")
        return dt.isoformat()
    pattern = '%Y-%m-%d' if re.match(r'^\d{4}-',s) else '%d/%m/%Y' if '/' in s else '%d-%m-%Y'
    return datetime.strptime(s,pattern).date().isoformat()

def split_fields(body):
    # Merge standalone labels before applying positional fallback.
    parts = [s.strip(' \t•') for s in re.split(r'[\r\n;]+|,\s+',body.replace('*','')) if s.strip()]
    result=[]
    pending=None
    for line in parts:
        line=re.sub(r'^[-•]\s+', '', line)
        key,sep,val=line.partition(':')
        name=fold(key.strip().rstrip('.'))
        label=next((f for f,p in zip(FIELDS,LABELS) if re.fullmatch(p,name)),None)
        if sep and not label:
            label=next((f for f,p in zip(FIELDS,LABELS) if re.match('(?:'+p+r')\b',name)),None)
            if not label: return []
        if label:
            if pending: return []
            if not val.strip():
                pending=label
                continue
            result.append((label,val.strip()))
        elif pending:
            result.append((pending,line))
            pending=None
        else:
            match=re.fullmatch(r'(referencia|ref\.?|monto|telefono|fecha|titular|nombre|celular)\s*(?:#|-)?\s+(.+)',fold(line))
            if match:
                field=next(f for f,p in zip(FIELDS,LABELS) if re.fullmatch(p,match[1].rstrip('.')))
                result.append((field,line[match.start(2):]))
            else:
                result.append((None,line))
    return [] if pending else result

def parse(body,today=None):
    if not isinstance(body,str) or len(body)>1500:
        return {}
    today=today or datetime.now(timezone(timedelta(hours=-4))).date()
    lines=split_fields(body)
    out={}
    for n,(field,val) in enumerate(lines):
        if not field:
            if len(lines)!=6: return {}
            field=FIELDS[n]
        if field in out:
            return {}
        val=val.strip()
        if field=='holder':
            if not re.fullmatch(r"[^\W\d_]+(?:[ '\-]+[^\W\d_]+)+",val): return {}
        elif field=='date':
            try:
                val=payment_date(val,today)
            except ValueError:
                return {}
        elif field=='phone':
            val=re.sub(r'[\s()+-]','',val)
            if not re.fullmatch(r'(58|0)?4\d{9}',val): return {}
            val='58'+val[-10:]
        elif field=='bank':
            label=re.sub(r'^banco (?:del? )?','',fold(val))
            val=BANKS.get(label,label)
            if not re.fullmatch('0[0-9]{3}',val): return {}
        elif field=='amount':
            val=re.sub(r'^(bs\.?|ves)\s*|\s*(bs\.?|ves)$','',val.lower()).strip()
            if not re.fullmatch(r'[0-9]{1,10}\.[0-9]{2}',val) or val.replace('.','').strip('0')=='': return {}
        elif not re.fullmatch(r'[0-9]{6,24}',val): return {}
        else: val=val[-6:]
        out[field]=val
    return out

def collect(db,key,fields,now,stamp):
    with sqlite3.connect(db,timeout=5) as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("CREATE TABLE IF NOT EXISTS replies(k TEXT PRIMARY KEY, started INTEGER, data TEXT, state TEXT)")
        c.execute("DELETE FROM replies WHERE started<=?",(now-86400,))
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='claims'").fetchone(): return
        row=c.execute("SELECT ts FROM claims WHERE id=?",('from:'+key,)).fetchone()
        if not row or not now-86400<row[0]<=stamp: return
        saved=c.execute("SELECT data,state FROM replies WHERE k=? AND started=?",(key,row[0])).fetchone()
        if saved and saved[1]!='partial': return
        data=json.loads(saved[0]) if saved else {}
        if any(k in data and data[k]!=v for k,v in fields.items()):
            if len(fields)!=6: return
            data={}
        data.update(fields)
        ready=set(data)==set(FIELDS)
        c.execute("INSERT OR REPLACE INTO replies VALUES(?,?,?,?)",(key,row[0],'' if ready else json.dumps(data),'checking' if ready else 'partial'))
        if ready: return data

async def portal(payload,secret):
    raw=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
    mac=hmac.digest(secret,raw,'sha256').hex()
    async with httpx.AsyncClient(timeout=100,follow_redirects=False) as client:
        r=await client.post(URL,content=raw,headers={'Content-Type':'application/json','X-Rapidito-Signature':mac})
        r.raise_for_status()
        return r.json()['state']

PAYMENT_GUIDE = """¡Hola! 👋 Con gusto te ayudamos a validar tu pago en *Wifi Rapidito*.

📸 Primero, envíanos una foto o captura legible del *comprobante de pago* por este chat.

Cuando te confirmemos que lo recibimos, envía estos datos en *un solo mensaje*, uno por línea y en este orden:

1. Nombre completo del titular del servicio
2. Fecha del pago (DD/MM/AAAA)
3. Código del banco de origen (4 dígitos)
4. Teléfono desde el que hiciste el Pago Móvil
5. Monto exacto en Bs, con punto y dos decimales (ejemplo 23724.16)
6. Últimos 6 dígitos de la referencia

Escribe solo los datos, sin numerarlos. ¡Gracias! ⚡"""

def wants_validation(body):
    if not isinstance(body,str) or len(body)>240:
        return False
    s=' '.join(re.sub(r'[^a-z0-9]+',' ',fold(body)).split())
    return bool(re.fullmatch(
        r'(?:(?:hola|buenas|buenos dias|buen dia|buenas tardes|buenas noches|por favor) )*'
        r'(?:(?:quiero|quisiera|necesito|deseo|me gustaria|como puedo|como hago para|me ayudan a|me puedes ayudar a) )?'
        r'(?:validar|verificar|reportar|confirmar|validacion de) (?:(?:un|mi|el|este) )?pago(?: movil)?'
        r'(?: (?:por favor|porfa|gracias))?',s))

SUPPORT = """¡Hola! 👋 Gracias por escribir a *Wifi Rapidito*.

Para reportar una falla de internet o solicitar un cambio de clave de tu Wi-Fi, contacta a *Soporte Técnico* por WhatsApp al *0424-2268245*.

👉 Abre el chat aquí https://wa.me/584242268245

Indica el nombre del titular y tu sector. Cuéntanos brevemente qué necesitas.

🔒 Por seguridad, no compartas tu contraseña ni códigos de verificación."""

def needs_support(body):
    if not isinstance(body,str) or len(body)>4096:
        return False
    s=' '.join(re.sub(r'[^a-z0-9]+',' ',fold(body)).split())
    s=re.sub(r'\bwi fi\b','wifi',s)
    if re.search(r'\b(?:clave dinamica|clave bancaria|pago movil|banco|banesco|transferencia|token|otp)\b',s):
        return False
    if re.search(r'\b(?:cambi\w*|modific\w*|restablec\w*|recuper\w*|olvid\w*|nueva|reinici\w*)\b.{0,42}\b(?:clave|contrasena|password)\b|\b(?:clave|contrasena|password)\b.{0,28}\b(?:nueva|cambi\w*|wifi|router)\b',s):
        return True
    if re.search(r'\b(?:sin (?:internet|conexion|senal|servicio|wifi)|no (?:tengo|tenemos|hay|me llega|nos llega|agarra) (?:el |la )?(?:internet|conexion|senal|servicio|wifi)|luz roja|fibra (?:rota|partida|cortada)|soporte tecnico|no (?:puedo|podemos) navegar)\b',s):
        return True
    if re.search(r'\b(?:pago|pagos|pagar|factura|referencia|comprobante|portal|mensualidad|aplicacion)\b',s):
        return False
    issue=r'\b(?:fallas?|fallando|malo|mala|averia|problemas?|inconvenientes?|intermiten\w*|inestable|lent[oa]|lentisim[oa]|caid[oa]|se (?:me |nos )?(?:va|fue|cae|cayo|corta|desconecta)|no (?:me )?(?:sirve|funciona|conecta|carga|prende|navega|agarra)|baja velocidad|mala senal|perdida de paquetes)\b'
    network=r'\b(?:internet|inter|wifi|red|router|modem|onu|ont|conexion|servicio|senal|fibra|conectividad)\b'
    return bool(re.search(issue,s) and (re.search(network,s) or re.search(r'\b(?:falla|fallas|averia|mala senal|baja velocidad|perdida de paquetes)\b',s)))

def reserve_notice(db,key,now):
    with sqlite3.connect(db,timeout=5) as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('CREATE TABLE IF NOT EXISTS support_notice(k TEXT PRIMARY KEY, ts INTEGER)')
        c.execute('DELETE FROM support_notice WHERE ts<=?',(now-3600,))
        return c.execute('INSERT OR IGNORE INTO support_notice VALUES(?,?)',(key,now)).rowcount==1

async def send_notice(b,sender,key,now,body):
    if not await asyncio.to_thread(reserve_notice,b.db,key,now):
        return
    async with httpx.AsyncClient(headers={'Authorization':'Bearer '+b.token},timeout=15,follow_redirects=False) as client:
        response=await client.post(b.base+'1118845377970998/messages',json={
            'messaging_product':'whatsapp','to':sender,'type':'text',
            'text':{'body':body,'preview_url':False}})
        response.raise_for_status()
        print('COBROS notice accepted',flush=True)


async def handle(b,msg):
    now=int(time.time())
    sender=msg.get('from','')
    stamp=int(msg.get('timestamp',0))
    if not re.fullmatch(r'58[4]\d{9}',sender) or not -60<=now-stamp<3600: return
    body=msg.get('text',{}).get('body','')
    fields=parse(body,datetime.fromtimestamp(stamp,timezone(timedelta(hours=-4))).date())
    key=hmac.digest(b.secret,sender.encode(),'sha256').hex()
    if not fields:
        if wants_validation(body):
            mid=msg.get('id') or str(stamp)
            notice=hmac.digest(b.secret,('guide:'+key+':'+mid).encode(),'sha256').hex()
            await send_notice(b,sender,notice,now,PAYMENT_GUIDE)
        elif needs_support(body):
            await send_notice(b,sender,key,now,SUPPORT)
        return
    data=await asyncio.to_thread(collect,b.db,key,fields,now,stamp)
    if not data: return
    state='review'
    try:
        secret=(Path(b.db).parent/'portal-key').read_bytes().strip()
        if len(secret)!=64: raise ValueError()
        result=await portal(dict(data,sender=sender,ts=now,nonce=os.urandom(20).hex()),secret)
        if result in ('registered','submitted','review','reserved'): state=result
    finally:
        with sqlite3.connect(b.db) as c:
            c.execute("UPDATE replies SET state=? WHERE k=? AND state='checking'",(state,key))
        print("COBROS validation",state,flush=True)
