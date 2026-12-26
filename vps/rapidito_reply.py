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

PROMO_NOTE = 'Si pagaste en la promoción de pronto pago, agrega una línea que diga «Pagué en promoción».'

def promotion_lines(body):
    """Only an explicit statement from the sender, never OCR or an inferred price."""
    if not isinstance(body,str) or len(body)>1500:
        return body, None
    rest=[]
    claim=None
    for line in body.splitlines():
        clean=' '.join(fold(line).strip(' .!,¡*').split())
        clean=re.sub(r'^(?:hola|buenos dias|buenas tardes|buenas noches)[, ]+', '', clean)
        if re.fullmatch(r'(?:no (?:pague|pago|participe) (?:en |con |por )?(?:la )?(?:promo(?:cion)?|pronto pago)|sin promocion|pago regular)',clean):
            claim=False
        elif claim is not False and clean in ('en promo','en promocion','si corresponde a la promocion de pronto pago'):
            claim=True
        elif claim is not False and re.fullmatch(
            r'(?:(?:yo )?(?:ya )?(?:pague|pago|cancele|pago realizado|realice (?:el |mi )?pago|hice (?:el |mi )?pago|mi pago (?:fue|es)|aproveche|me acogi)(?: (?:en|con|por|de|a|del))? )?'
            r'(?:(?:la|el) )?(?:promo(?:cion)?(?: de inicio)?(?: (?:por |de )?pronto pagos?)?|pronto pagos?)'
            r'(?: (?:de |por )?\$?19(?:[.,]00)? *(?:\$|usd|dolares)?)?',clean):
            claim=True
        else:
            rest.append(line)
    return '\n'.join(rest),claim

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

def collect(db,key,fields,now,stamp,ocr=False):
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
        hints=set(data.pop('_ocr',[]))
        if ocr:
            hints.update(fields)
        else:
            for k in hints.intersection(fields):
                data.pop(k,None)
            hints.difference_update(fields)
        if any(k in data and data[k]!=v for k,v in fields.items()):
            if not set(FIELDS).issubset(fields) and any(
                    k!='early_payment' and k in data and data[k]!=v for k,v in fields.items()): return
            if set(FIELDS).issubset(fields): data={k:v for k,v in data.items() if k=='early_payment'}
        data.update(fields)
        ready=set(FIELDS).issubset(data)
        if hints and not ready: data["_ocr"]=sorted(hints)
        c.execute("INSERT OR REPLACE INTO replies VALUES(?,?,?,?)",(key,row[0],'' if ready else json.dumps(data),'checking' if ready else 'partial'))
        if ready: return data

async def portal(payload,secret):
    raw=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
    mac=hmac.digest(secret,raw,'sha256').hex()
    async with httpx.AsyncClient(timeout=100,follow_redirects=False) as client:
        r=await client.post(URL,content=raw,headers={'Content-Type':'application/json','X-Rapidito-Signature':mac})
        r.raise_for_status()
        return r.json()['state']

PAYMENT_GUIDE = """¡Hola! 👋 Para validar tu pago en *Wifi Rapidito*, envía una foto completa y legible del comprobante. 📸
También necesitamos el nombre y apellido del titular del servicio y el teléfono desde el que hiciste el Pago Móvil. Puedes escribirlos junto a la foto o después.""" + "\n" + PROMO_NOTE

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


CARACAS = timezone(timedelta(hours=-4))
PROMISE_URL = 'https://www.wifirapidito.com/proxy_promises.php'
REVIEW = 'No pude confirmar el registro de tu promesa. Por favor, solicita atención de un asesor en este chat antes de volver a intentarlo.'
CLOSED = 'Las solicitudes de promesa de pago se reciben desde el día 13 hasta el último día de cada mes. Por favor, escríbenos durante ese plazo. 🤝'

def promise_limit(today):
    return (today.replace(day=28)+timedelta(days=4)).replace(day=5)

def promise_prompt(today):
    if today.day<13:
        return CLOSED
    return (f'¡Hola! 👋 Con gusto te ayudamos a solicitar una *promesa de pago* en Wifi Rapidito.\n\n'
            '¿A nombre de quién está el servicio y qué día te comprometes a pagar?\n'
            'Puedes enviar el *nombre completo del titular* y la *fecha de pago* (DD/MM/AAAA) juntos o por separado.\n\n'
            f'Puedes elegir desde hoy hasta el *{promise_limit(today):%d/%m/%Y}*, inclusive. Debes tener una sola factura pendiente y escribir desde el número registrado. Para cancelar la solicitud, escribe *cancelar*.')

def wants_promise(body):
    s=' '.join(re.sub('[^a-z ]',' ',fold(body)).split())
    return bool(re.search(r'\b(?:promesa(?: de pago)?|prorroga de pago|compromiso de pago)\b',s)
                and not re.search(r'\b(?:no quiero|cancelar|anular|ya tengo|ya hice|consultar|estado de|incumpli|modificar|cambiar)\b',s))

def promise_details(body,today):
    s=re.sub(r'^(?:titular|nombre(?: del titular)?)\s*:\s*','',body.strip(),flags=re.I)
    m=re.fullmatch(r"([^\W\d_]+(?:[ '\-]+[^\W\d_]+)+?)[,\s]+(?:(?:fecha(?: de pago)?|para)\s*:?\s*)?(?:el (?:dia |día )?)?(\d{1,2}(?:[/-]\d{1,2}(?:[/-]\d{4})?| (?:de )?[a-z]+(?: (?:de )?\d{4})?)?)",s,re.I)
    if not m or len(m[1])>120:
        return None
    due=promise_date(m[2],today)
    return (m[1],due) if due else None

def promise_date(raw,today):
    parts=re.split(r'[/-]| (?:de )?',fold(raw))
    try:
        day=int(parts[0])
        end=promise_limit(today)
        month=(end.month if day<=5 else today.month) if len(parts)==1 else (int(parts[1]) if parts[1].isdigit() else MONTHS.index(parts[1])+1)
        year=int(parts[2]) if len(parts)==3 else (end.year if month==end.month else today.year)
        due=today.replace(year=year,month=month,day=day)
        return due if today<=due<=end else None
    except ValueError:
        return None

def promise_name(name):
    return ' '.join(unicodedata.normalize('NFC',name.lower()).translate(str.maketrans('áéíóúü','aeiouu')).split())

async def promise_invoice(get,holder,sender):
    seen=set()
    found=[]
    count=None
    for page in range(40):
        data=await get(f'clientes/?limit=300&offset={len(seen)}')
        if page==0:
            count=data['count']
        if count!=data['count'] or not data['results']:
            raise ValueError()
        for c in data['results']:
            sid=str(c['id_servicio'])
            if sid in seen or not re.fullmatch('[1-9][0-9]{0,14}',sid):
                raise ValueError()
            seen.add(sid)
            if promise_name(c['nombre'])==promise_name(holder):
                phone=re.sub(r'[() +.-]','',str(c.get('telefono') or ''))
                if phone in (sender,'0'+sender[2:],sender[2:]):
                    found.append(sid)
        if not data.get('next'):
            break
    if len(seen)!=count or data.get('next') or len(found)!=1:
        return None,'No pude identificar un único servicio. Verifica el nombre completo del titular y escribe desde el WhatsApp registrado. Si necesitas ayuda, solicita atención de un asesor.'
    sid=found[0]
    balance=await get(f'clientes/{sid}/saldo/')
    if balance.get('next'):
        return None,REVIEW
    bills=balance['facturas']
    if not isinstance(bills,list):
        raise ValueError()
    if not bills:
        return None,'No encontramos facturas pendientes para este servicio. No se registró ninguna promesa.'
    if len(bills)>1:
        return None,'Tienes más de una factura pendiente. Para solicitar una promesa, primero debes quedar con una sola factura por pagar.'
    invoice=str(bills[0]['id'])
    if not re.fullmatch('[1-9][0-9]{0,14}',invoice):
        raise ValueError()
    f=await get(f'facturas/{invoice}/')
    if (str(f['id_factura'])!=invoice or promise_name(f['cliente']['nombre'])!=promise_name(holder)
        or {str(a['servicio']['id_servicio']) for a in f['articulos']}!={sid}
        or str(f['estado']).strip().lower() not in ('pendiente de pago','pendiente','1')
        or any(v for k,v in f.items() if 'promesa' in k.lower())):
        return None,REVIEW
    return (invoice,sid),None

async def service_state(get,sid):
    service=await get(f'clientes/{sid}/')
    if str(service.get('id_servicio'))!=sid:
        return None
    return str(service.get('estado','')).strip().lower()

async def activation_note(get,sid):
    for delay in (0,2,5):
        if delay:
            await asyncio.sleep(delay)
        try:
            status=await service_state(get,sid)
        except (httpx.HTTPError,ValueError,AttributeError):
            continue
        if status=='activo':
            return '✅ WispHub confirmó que tu servicio está activo.'
        if status!='suspendido':
            break
    return 'Solicitamos la reactivación de tu servicio. Si sigues sin conexión en unos minutos, solicita ayuda en este chat. No necesitas repetir la promesa.'

def promise_store(db,key,action,now):
    with sqlite3.connect(db,timeout=6) as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('CREATE TABLE IF NOT EXISTS promise_sessions(k TEXT PRIMARY KEY, ts INTEGER)')
        c.execute('DELETE FROM promise_sessions WHERE ts<=?',(now-3600,))
        if action=='start':
            c.execute('INSERT OR REPLACE INTO promise_sessions(k,ts) VALUES(?,?)',(key,now))
        elif action=='submit':
            c.execute('CREATE TABLE IF NOT EXISTS promise_sent(k TEXT PRIMARY KEY, ts INTEGER)')
            return c.execute('INSERT OR IGNORE INTO promise_sent VALUES(?,?)',(key,now)).rowcount==1
        elif action=='close':
            return c.execute('DELETE FROM promise_sessions WHERE k=?',(key,)).rowcount==1
        else:
            return c.execute('SELECT ts FROM promise_sessions WHERE k=?',(key,)).fetchone()

async def register_promise(b,sender,holder,due,today):
    async with httpx.AsyncClient(timeout=15,follow_redirects=False) as client:
        async def get(path):
            r=await client.get('https://api.wisphub.app/api/'+path,headers={'Authorization':'Api-Key '+os.environ['WISPHUB_API_KEY'],'Accept':'application/json'})
            return r.raise_for_status().json()
        target,reason=await promise_invoice(get,holder,sender)
        if reason:
            return reason
        invoice,sid=target
        status=await service_state(get,sid)
        if status not in ('activo','suspendido'):
            return REVIEW
        activate=status=='suspendido'
        if today!=datetime.now(CARACAS).date() or today.day<13 or not today<=due<=promise_limit(today):
            return CLOSED
        lock=hmac.digest(b.secret,('promise:'+invoice).encode(),'sha256').hex()
        if not await asyncio.to_thread(promise_store,b.db,lock,'submit',int(time.time())):
            return 'Ya recibimos una solicitud para esta factura. Para verificar su estado, solicita atención de un asesor.'
        r=await client.post(PROMISE_URL,json={'id_factura':int(invoice),'fecha_limite':due.isoformat(),'accion':int(activate),'comentarios':'Promesa solicitada por WhatsApp'})
        if r.status_code==423:
            return 'Tu servicio tiene una restricción temporal para nuevas promesas. Solicita atención de un asesor para consultar los detalles.'
        if r.status_code not in (200,201):
            return REVIEW
        result=r.json()
        if not isinstance(result,dict) or not result or result.get('error') or result.get('errors') or result.get('success') is False:
            return REVIEW
        if str(result.get('id_factura',invoice))!=invoice or str(result.get('fecha_limite',due.isoformat()))[:10]!=due.isoformat():
            return REVIEW
        if not (result.get('id_promesa') or result.get('id') or result.get('success') is True or r.status_code==201):
            return REVIEW
        note=await activation_note(get,sid) if activate else ''
        return f'✅ WispHub registró tu promesa de pago para el *{due:%d/%m/%Y}*. {note} Recuerda pagar a más tardar ese día y enviarnos tu comprobante. ¡Gracias por tu compromiso!'

def promise_parts(body,today):
    """Extract a holder independently of the validity of the requested date."""
    text=' '.join(body.strip(' .!¡').split())
    text=re.sub(r'^(?:hola[, ]+)?soy +','',text,flags=re.I)
    text=re.sub(r'^(?:titular|nombre(?: del titular)?)(?: es |: *| +)','',text,flags=re.I)
    text=re.sub(r'\b(?:(?:quiero|solicito|necesito) +)?(?:una +)?promesa(?: de pago)?\b',' ',text,flags=re.I)
    text=' '.join(text.split())
    text=re.sub(r'\bfecha(?: de (?:la|pago))?(?: es)?\s*:?\s*',' ',text,flags=re.I)
    text=' '.join(text.split())
    match=re.search(r"(?<!\S)(?:(?:para +)?(?:el +)?(?:d[ií]a +)?)?(\d{1,2}(?:[/-]\d{1,2}(?:[/-]\d{4})?| (?:de )?[a-z]+(?: (?:de )?\d{4})?)?)$",text,re.I)
    holder=text[:match.start()].strip(' ,') if match else text
    if holder and match and (re.search(r'\d',holder) or re.search(
            r'\b(no|cancelar|anular|modificar|cambiar|ya tengo|ya hice|consultar|estado de|o)\b',fold(holder))):
        return None,None,'ambiguous'
    if (len(holder)>120 or not re.fullmatch(r"[^\W\d_]+(?:[ '\-]+[^\W\d_]+)+",holder)
            or re.search(r'\b(ya|te|envie|hola|quiero|necesito|pago|para|gracias|buenas|no|si|datos|informacion|procesala|favor|prorroga|compromiso|solicito|pagar|hasta|es|mi|me|del servicio)\b',fold(holder))):
        holder=None
    if not match:
        return holder,None,'ambiguous' if re.search(r'\d',text) else None
    raw=match[1]
    due=promise_date(raw,today)
    return holder,due,None if due else raw

def promise_step(db,key,body,now,stamp,today):
    # Serialize partial replies and consume a completed request only once.
    with sqlite3.connect(db,timeout=6) as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('CREATE TABLE IF NOT EXISTS promise_sessions(k TEXT PRIMARY KEY, ts INTEGER)')
        if 'draft' not in {row[1] for row in c.execute('PRAGMA table_info(promise_sessions)')}:
            c.execute('ALTER TABLE promise_sessions ADD COLUMN draft TEXT')
        c.execute('DELETE FROM promise_sessions WHERE ts<=?',(now-3600,))
        row=c.execute('SELECT ts,draft FROM promise_sessions WHERE k=?',(key,)).fetchone()
        if not row and not wants_promise(body):
            return None
        start,data=row or (now,None)
        if stamp<start-2:
            return ''
        if fold(body.strip()) in ('cancelar','cancelar solicitud','cancelar promesa','cancelar promesa de pago'):
            c.execute('DELETE FROM promise_sessions WHERE k=?',(key,))
            return 'Solicitud cancelada. No se registró ninguna promesa.'
        sent=datetime.fromtimestamp(stamp,CARACAS).date()
        if (today.day<13 or sent.day<13 or sent.month!=today.month
                or datetime.fromtimestamp(start,CARACAS).date().month!=today.month):
            c.execute('DELETE FROM promise_sessions WHERE k=?',(key,))
            return CLOSED
        draft=json.loads(data or '{}')
        holder,due,bad=promise_parts(body,today)
        if holder:
            prior=draft.get('holder','')
            if not prior or fold(prior)!=fold(holder) or (not holder.isascii() and prior.isascii()) or 'ñ' in holder.lower():
                draft['holder']=holder
        if bad:
            draft.pop('due',None)
            draft['bad']=bad
        if due:
            draft['due']=due.isoformat()
            draft.pop('bad',None)
        holder=draft.get('holder')
        due=datetime.fromisoformat(draft['due']).date() if draft.get('due') else None
        if due and due>=today and holder:
            c.execute('DELETE FROM promise_sessions WHERE k=?',(key,))
            return holder,due
        limit=promise_limit(today)
        if draft.get('bad') or holder:
            bad=draft.get('bad')
            reason=''
            if bad:
                reason=('No pude identificar una fecha única. ' if bad=='ambiguous' else
                        f'La fecha {bad} no es válida para esta solicitud. ')
            prompt=reason+f'Indica solo la fecha de pago entre el {today:%d/%m/%Y} y el {limit:%d/%m/%Y} (DD/MM/AAAA).'
            asked='date-error' if bad else 'date'
        elif due:
            asked='holder'
            prompt='¿Cuál es el nombre completo del titular del servicio? Ya tenemos la fecha.'
        else:
            asked='both'
            prompt=promise_prompt(today)
        repeat=draft.get('asked')==asked
        draft['asked']=asked
        c.execute('INSERT OR REPLACE INTO promise_sessions(k,ts,draft) VALUES(?,?,?)',(key,start,json.dumps(draft)))
        return '' if repeat else prompt

async def promise_chat(b,msg,sender,key,body,now,stamp):
    today=datetime.fromtimestamp(now,CARACAS).date()
    details=await asyncio.to_thread(promise_step,b.db,key,body,now,stamp,today)
    if not isinstance(details,tuple):
        return details
    try:
        return await register_promise(b,sender,*details,today)
    except Exception:
        print('COBROS promise review',flush=True)
        return REVIEW

MENU = ('¡Hola! 👋 Soy Rapidito, el asistente de *Wifi Rapidito*. ¿En qué puedo ayudarte?\n\n'
        'Escribe *validar pago*, *promesa de pago* o *soporte técnico*. Si ya pagaste, puedes enviar una foto legible del comprobante.')
PROMPTS = {
    'holder':'👤 Nombre y apellido del titular del servicio',
    'phone':'📱 Teléfono desde el que hiciste el Pago Móvil',
    'date':'Fecha del pago (DD/MM/AAAA)',
    'bank':'Banco de origen (nombre o código de 4 dígitos)',
    'amount':'Monto exacto en Bs (ejemplo 23724.16)',
    'reference':'Últimos 6 dígitos de la referencia',
}

def prompt(data):
    missing=[v for k,v in PROMPTS.items() if k not in data]
    note='' if 'early_payment' in data else '\n\n'+PROMO_NOTE
    return ('¡Gracias por tu comprobante! 👋 Para validar tu pago en *Wifi Rapidito*, envíanos lo que falta, un dato por línea.\n\n'
            + '\n'.join(missing) + note)

READY = prompt({})

def read_fields(text,today):
    """OCR is a hint only. Never derive the holder, phone or promotion from it."""
    s=fold(text[:32000])
    out={}
    def unique(key,values):
        values=set(values)
        if len(values)==1:
            out[key]=values.pop()
    dates=re.findall(r'\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{4}|\d{4}-\d\d-\d\d)\b',s)
    if len(set(dates))==1:
        try:
            date=payment_date(dates[0],today)
            if date<=today.isoformat():
                out['date']=date
        except ValueError:
            pass
    refs=re.findall(r'\b(?:ref(?:erencia)?|operacion|transaccion|comprobante|tpago)\b[\s.:#º°-]{0,12}(\d{6,24})\b',s)
    unique('reference',[x[-6:] for x in refs])
    money=r'(?<![\d.,])(\d{1,3}(?:\.\d{3})+,\d{2}|\d{1,3}(?:,\d{3})+\.\d{2}|\d{1,10}[.,]\d{2})(?![\d.,])'
    values=re.findall(r'\b(?:bs|ves|monto|importe)\b[.):\s-]{0,10}'+money,s)
    values+=re.findall(money+r'\s*(?:bs|ves)\b',s)
    amounts=[re.sub('[.,]','',v[:-3])+'.'+v[-2:] for v in values]
    unique('amount',[v for v in amounts if parse('Monto: '+v,today)])
    # Only source labels, never the receiving bank or a phone prefix.
    banks=[]
    for value in re.findall(r'\b(?:banco (?:emisor|de origen|origen)|entidad emisora|origen)\s*:?\s*([^\n]{1,70})',s):
        code=re.match(r'(0\d{3})(?!\d)',value)
        if code and code[1] in BANKS.values():
            banks.append(code[1])
        if not code:
            for name,num in BANKS.items():
                if re.match(r'(?:banco (?:de |del )?)?'+name+r'\b',value):
                    banks.append(num)
    if re.search(r'\bpago\s*movil\s*bdv\b',s):
        banks.append('0102')
    if re.search(r'\benviar\s+tpago\b',s) and 'mercantil' in s:
        banks.append('0105')
    unique('bank',banks)
    return out

def partial_data(db,key,stamp):
    with sqlite3.connect(db) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='replies'").fetchone():
            return {}
        row=c.execute("SELECT data FROM replies WHERE k=? AND started=? AND state='partial'",(key,stamp)).fetchone()
        return json.loads(row[0]) if row else {}

def short_reply(body,today):
    # A bare name is allowed only during receipt intake.
    if not isinstance(body,str) or len(body)>500:
        return {}
    body=re.sub(r'\s*[,;]?\s+(?=(?:\+?58|0)?4(?:[ ()-]*\d){9}\s*$)','\n',body.strip())
    fields={}
    for line in body.splitlines():
        line=line.strip()
        if not line: continue
        value=receipt_parts(line,today)
        if not value and re.fullmatch(r'\d{1,10},\d\d',line):
            value=parse('Monto: '+line.replace(',','.'),today)
        if not value and not re.search(r'\b(hola|gracias|buenas?|buenos|pago|pague|pagar|cancele|cancelar|validar|internet|wifi|promocion|promo|servicio|tengo|quiero|ayuda|espero|favor|listo|soporte|confirmar|enviado|promesa|cuando|comprobante|no|si|mi|ya|ok|esta|para|pueden|necesito|banco|nombre|titular)\b',fold(line)) and 2<=len(line.split())<=6:
            value=parse('Titular: '+line,today)
        if not value or fields.keys() & value.keys(): return {}
        fields.update(value)
    return fields

RESULTS = {
    'registered':'✅ Tu pago quedó registrado y WispHub confirmó que el servicio está activo. ¡Gracias por tu pago!',
    'submitted':'El banco confirmó el pago. Aún falta confirmar el registro y la activación en WispHub. No repitas el pago.',
    'checking':'Estamos verificando tu pago. No necesitas enviarlo nuevamente.',
    'review':'No pude confirmar el registro de tu pago. Solicita la revisión de un asesor en este chat. No vuelvas a pagar.',
    'reserved':'El registro de tu pago necesita revisión de un asesor. No repitas el pago ni el reporte.'
}

def current_receipt(db,key,now):
    with sqlite3.connect(db,timeout=5) as c:
        tables={x[0] for x in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'claims' not in tables:
            return None
        row=c.execute("SELECT ts FROM claims WHERE id=? AND ts>?",('from:'+key,now-86400)).fetchone()
        if not row:
            return None
        state=c.execute('SELECT state FROM replies WHERE k=? AND started=?',(key,row[0])).fetchone() if 'replies' in tables else None
        return (row[0],state[0] if state else 'partial')

async def follow_up(b,sender,key,now,body,has_fields=False):
    s=' '.join(re.sub('[^a-z0-9]+',' ',fold(body)).split())
    if not has_fields and (not s or s in ('ok','gracias','muchas gracias','listo','perfecto','de acuerdo','ok gracias','entendido','cancelar')):
        return
    current=await asyncio.to_thread(current_receipt,b.db,key,now)
    if current and (has_fields or current[1]=='partial' or re.search(r'\b(pago|pague|pagado|referencia|comprobante|validar|activar|validaron|registro|transferencia)\b',s)):
        started,state=current
        reply=RESULTS.get(state,READY)
        tag=f'receipt:{started}:{state}'
    elif has_fields or re.search(r'\b(pague|comprobante|reportar mi pago|validen mi pago|hice el pago)\b',s):
        reply,tag=PAYMENT_GUIDE,'guide'
    else:
        reply,tag=MENU,'menu'
    if current and current[1]=='partial':
        saved=await asyncio.to_thread(partial_data,b.db,key,current[0])
        reply=prompt(saved)
        tag+=':'+','.join(sorted(saved))
    await send_notice(b,sender,tag+':'+key,now,reply)

def receipt_parts(body,today):
    """Only after a receipt. Never infer a holder from unrelated chat text."""
    if not isinstance(body,str) or len(body)>1500:
        return {}
    result={}
    for line in body.strip().splitlines():
        line=line.strip()
        if not line:
            continue
        value=parse(line,today)
        if not value:
            raw=fold(line)
            if raw in BANKS or re.fullmatch(r'0[0-9]{3}',raw) or raw.startswith('banco '):
                label='Banco'
            elif re.fullmatch(r'(?:58|0)?4[0-9]{9}',re.sub(r'[+() -]','',raw)):
                label='Telefono'
            elif raw=='hoy' or re.fullmatch(r'\d{1,2}[/-]\d{1,2}[/-]\d{4}',raw):
                label='Fecha'
            elif re.fullmatch(r'\d{1,10}\.\d{2}',raw):
                label='Monto'
            elif re.fullmatch(r'\d{6}',raw):
                label='Referencia'
            else:
                return {}
            value=parse(label+': '+line,today)
        if not value or result.keys() & value.keys():
            return {}
        result.update(value)
    return result

async def handle(b,msg):
    now=int(time.time())
    sender=msg.get('from','')
    stamp=int(msg.get('timestamp',0))
    if not re.fullmatch(r'58[4]\d{9}',sender) or not -60<=now-stamp<3600: return
    body=msg.get('text',{}).get('body','')
    body,claim=promotion_lines(body)
    fields=parse(body,datetime.fromtimestamp(stamp,timezone(timedelta(hours=-4))).date())
    key=hmac.digest(b.secret,sender.encode(),'sha256').hex()
    if not fields and isinstance(body,str) and not needs_support(body) and not wants_promise(body):
        receipt=await asyncio.to_thread(current_receipt,b.db,key,now)
        if receipt and receipt[1]=='partial' and not await asyncio.to_thread(promise_store,b.db,key,'read',now):
            fields=short_reply(body,datetime.fromtimestamp(stamp,CARACAS).date())
    if claim is not None and (fields or not body.strip()):
        fields['early_payment']=claim
    if not fields or (set(fields)<={'holder','date'} and (wants_promise(body) or await asyncio.to_thread(promise_store,b.db,key,'read',now))):
        if wants_validation(body):
            mid=msg.get('id') or str(stamp)
            notice=hmac.digest(b.secret,('guide:'+key+':'+mid).encode(),'sha256').hex()
            if await asyncio.to_thread(current_receipt,b.db,key,now):
                await follow_up(b,sender,key,now,body,True)
            else:
                await send_notice(b,sender,notice,now,PAYMENT_GUIDE)
        elif needs_support(body):
            await send_notice(b,sender,key,now,SUPPORT)
        elif isinstance(body,str) and len(body)<=500:
            reply=await promise_chat(b,msg,sender,key,body,now,stamp)
            if reply=='':
                return
            if reply:
                mid=msg.get('id') or str(stamp)+body
                notice=hmac.digest(b.secret,('promise-msg:'+key+':'+mid).encode(),'sha256').hex()
                await send_notice(b,sender,notice,now,reply)
            else:
                await follow_up(b,sender,key,now,body)
        return
    data=await asyncio.to_thread(collect,b.db,key,fields,now,stamp)
    if not data:
        if msg.get('id'):
            await follow_up(b,sender,key,now,body,True)
        return
    state='review'
    try:
        secret=(Path(b.db).parent/'portal-key').read_bytes().strip()
        if len(secret)!=64: raise ValueError()
        result=await portal(dict(data,sender=sender,ts=now,nonce=os.urandom(20).hex()),secret)
        if result in ('registered','submitted','review','reserved'): state=result
    except (OSError,httpx.HTTPError,ValueError,KeyError,TypeError):
        state='review'
    finally:
        with sqlite3.connect(b.db) as c:
            c.execute("UPDATE replies SET state=? WHERE k=? AND state='checking'",(state,key))
        print("COBROS validation",state,flush=True)

    await follow_up(b,sender,key,int(time.time()),body,True)
