import unittest, time, tempfile, asyncio
from unittest.mock import patch, AsyncMock
from vps.rapidito_reply import *
from vps.rapidito_cobros import Billing,reserve

BODY="Cliente Prueba\n01/01/2026\nBanco de Venezuela\n04120000000\n1234.50 Bs\n000123456"
class Replies(unittest.IsolatedAsyncioTestCase):
    def test_parse(self):
        result=parse(BODY)
        self.assertEqual(result,dict(holder='Cliente Prueba',date='2026-01-01',bank='0102',phone='584120000000',amount='1234.50',reference='123456'))
        for wrong in ["hola",BODY.replace('01/01','31/02'),BODY.replace('000123456','1234'),BODY.replace('1234.50','1.234'),BODY+"\nextra"]:
            self.assertEqual(parse(wrong),{})
        self.assertEqual(parse("Nombre: Cliente Prueba\nMonto: 1234.50"),{'holder':'Cliente Prueba','amount':'1234.50'})
    async def test_gate(self):
        now=int(time.time())
        with tempfile.TemporaryDirectory() as d, patch('vps.rapidito_reply.portal',new_callable=AsyncMock,return_value='submitted') as fake, patch('vps.rapidito_reply.send_notice',new_callable=AsyncMock) as notice:
            b=Billing(b'key','dummy','v23.0',d+'/db')
            Path(d+'/portal-key').write_bytes(b'a'*64)
            sender='584140000000'
            msg=dict(type='text',timestamp=str(now),text=dict(body=BODY),**{'from':sender})
            await b.process(msg,None)
            fake.assert_not_awaited()
            reserve(b.db,hmac.digest(b.secret,sender.encode(),'sha256').hex(),'mid','sha',now)
            await b.process(dict(msg,**{'from':'584160000000'}),None)
            await b.process(dict(msg,text=dict(body='Titular: Cliente Prueba')),None)
            fake.assert_not_awaited()
            await asyncio.gather(*(b.process(msg,None) for i in range(3)))
            fake.assert_awaited_once()
            self.assertIn(RESULTS['submitted'],notice.await_args.args)

    def test_natural(self):
        today=datetime(2026,12,24).date()
        msg='María Pérez\n24 de diciembre\nBanco Venezuela\n04120000000\n1234.50\nReferencia\n7000123'
        expected=dict(holder='María Pérez',date='2026-12-24',bank='0102',phone='584120000000',amount='1234.50',reference='000123')
        for body in [msg,msg.replace('Referencia\n','Ref. '),msg.replace('\n',', '), msg.replace('24 de diciembre','24 diciembre del 2026'),msg.replace('Referencia','Referencia:')]:
            self.assertEqual(parse(body,today),expected)
        for bad in [msg.replace('24 de','23 de'),msg.replace('24 de','32 de'),msg+'\nReferencia: 100000',msg.replace('1234.50','1234,50'),msg.replace('7000123',''),msg.replace('Banco Venezuela','Banco desconocido')]:
            self.assertFalse(parse(bad,today))

    def test_support(self):
        for line in ['No tengo internet desde ayer','Se me cae el Wi-Fi','se cayó el internet','el internet está malo','no hay señal','el internet está lentísimo','el modem tiene una luz roja','hay una falla en mi sector','necesito cambiar mi contraseña','Cambio de clave','quiero una nueva clave del wifi','no me funciona el router','servicio intermitente','ya pagué y sigo sin internet']:
            self.assertTrue(needs_support(line),line)
        for line in [BODY,'Hola','me falló la transferencia','no funciona el pago de internet','cambio de clave bancaria','problemas con el portal','la factura del internet','quiero cambiar de plan','paso comprobante']:
            self.assertFalse(needs_support(line),line)
    async def test_support_notice(self):
        with tempfile.TemporaryDirectory() as d, patch('vps.rapidito_reply.portal',new_callable=AsyncMock) as bank, patch('httpx.AsyncClient.post',new_callable=AsyncMock) as post:
            post.return_value=httpx.Response(200,request=httpx.Request('POST','https://example.invalid'))
            b=Billing(b'key','fake','v23.0',d+'/db')
            msg={'from':'584140000000','type':'text','timestamp':str(int(time.time())),'text':{'body':'Necesito cambiar la clave'}}
            await asyncio.gather(*(b.process(msg,None) for _ in range(3)))
            post.assert_awaited_once()
            payload=post.await_args.kwargs['json']
            self.assertEqual(payload['to'],msg['from'])
            self.assertIn('https://wa.me/584242268245',payload['text']['body'])
            bank.assert_not_awaited()

    def test_validation_intent(self):
        for text in ['Quiero validar un pago','Hola, quisiera validar mi pago.','¿Cómo puedo verificar el pago?', 'Validar pago','Buenas tardes, necesito reportar un pago móvil por favor']:
            self.assertTrue(wants_validation(text),text)
        for text in [BODY,'No quiero validar un pago','Ya validé mi pago','quiero cambiar la clave','no tengo internet','cuánto debo','quiero pagar']:
            self.assertFalse(wants_validation(text),text)

    async def test_payment_guide(self):
        with tempfile.TemporaryDirectory() as d, patch('vps.rapidito_reply.collect') as collect_mock, patch('httpx.AsyncClient.post',new_callable=AsyncMock) as post:
            post.return_value=httpx.Response(200,request=httpx.Request('POST','https://example.invalid'))
            b=Billing(b'key','fake','v23.0',d+'/db')
            msg={'id':'example','from':'584140000000','type':'text','timestamp':str(int(time.time())),'text':{'body':'quiero validar un pago'}}
            await asyncio.gather(*(b.process(msg,None) for _ in range(3)))
            post.assert_awaited_once()
            payload=post.await_args.kwargs['json']
            self.assertEqual(payload['to'],msg['from'])
            self.assertEqual(payload['text']['body'],PAYMENT_GUIDE)
            for word in ['comprobante','titular','teléfono']:
                self.assertIn(word,PAYMENT_GUIDE)
            self.assertNotIn('6 dígitos',PAYMENT_GUIDE)
            collect_mock.assert_not_called()

    def test_promise_dates(self):
        for d in (1,5,12):
            self.assertEqual(promise_prompt(datetime(2027,1,d).date()),CLOSED)
        for date,end in [('2026-12-13','2027-01-05'),('2026-12-31','2027-01-05'),('2028-02-29','2028-03-05'),('2027-04-30','2027-05-05')]:
            today=datetime.fromisoformat(date).date()
            self.assertEqual(promise_limit(today).isoformat(),end)
            self.assertIn(promise_limit(today).strftime('%d/%m/%Y'),promise_prompt(today))
        today=datetime(2026,12,13).date()
        for text in ['Ana Pérez\n05/01/2027','Ana Pérez para el 5','Titular: Ana Pérez\nFecha: 5 de enero','Ana Pérez, 05/01']:
            self.assertEqual(promise_details(text,today),('Ana Pérez',promise_limit(today)))
        for text in ['06/01/2027','12/12/2026','32/12/2026','05/01/2028','31/02/2027']:
            self.assertIsNone(promise_details('Ana Pérez\n'+text,today))
        self.assertTrue(wants_promise('Hola, quiero una promesa de pago'))
        self.assertFalse(wants_promise('ya tengo una promesa de pago'))

    async def test_promise_checks(self):
        c=dict(id_servicio=13,nombre='Ana Pérez',telefono='04140000000')
        f=dict(id_factura=99,cliente=c,articulos=[dict(servicio=c)],estado='Pendiente de pago')
        async def check(bills,clients=None):
            rows=clients or [c]
            get=AsyncMock(side_effect=[dict(count=len(rows),results=rows),dict(facturas=bills),f])
            return (await promise_invoice(get,'Ana Perez','584140000000'))[0]
        bill=dict(id=99)
        self.assertEqual(await check([bill]),('99','13'))
        self.assertIsNone(await check([]))
        self.assertIsNone(await check([bill,bill]))
        self.assertIsNone(await check([bill],[dict(c,telefono='04120000000')]))
        self.assertIsNone(await check([bill],[c,dict(c,id_servicio=14)]))
        f['estado']='Pagada'
        self.assertIsNone(await check([bill]))

    async def test_promise_chat(self):
        with tempfile.TemporaryDirectory() as d, patch('vps.rapidito_reply.register_promise',new_callable=AsyncMock,return_value='ok') as register:
            b=Billing(b'key','fake','v23.0',d+'/db')
            async def say(text,day=13):
                now=int(datetime(2026,12,day,11,tzinfo=CARACAS).timestamp())
                return await promise_chat(b,{},'584140000000','x',text,now,now)
            self.assertEqual(await say('Promesa de pago',12),CLOSED)
            self.assertIsNone(await say('Ana Perez\n05/01/2027'))
            self.assertIn('titular',await say('Promesa de pago'))
            self.assertIn('DD/MM/AAAA',await say('Ana Perez\n06/01/2027'))
            register.assert_not_awaited()
            await asyncio.gather(*(say('Ana Perez\n05/01/2027') for _ in range(3)))
            register.assert_awaited_once()

    async def test_partial_promise(self):
        with tempfile.TemporaryDirectory() as d, patch('vps.rapidito_reply.register_promise',new_callable=AsyncMock,return_value='ok') as register:
            b=Billing(b'key','fake','v23.0',d+'/db')
            now=int(datetime(2026,12,25,12,tzinfo=CARACAS).timestamp())
            async def say(text,key='a',offset=0):
                return await promise_chat(b,{},'584140000000',key,text,now+offset,now+offset)
            with sqlite3.connect(b.db) as db:
                db.execute('CREATE TABLE promise_sessions(k TEXT PRIMARY KEY, ts INTEGER)')
            first=await say('Soy Ana Perez quiero una promesa de pago para el 31/12/2009')
            self.assertIn('31/12/2009',first)
            self.assertNotIn('titular',first)
            for text in ['Ana Pérez','Ana Pérez 05/12/2026','Titular es Ana Perez fecha de la promesa es el 05/12/2026',
                         'Ya te lo envie','Procesala','Ana Perez\n05/12/2026','promesa de pago','sí','05/01/2026']:
                self.assertEqual(await say(text),'')
            register.assert_not_awaited()
            self.assertEqual(await say('05/01/2027'),'ok')
            register.assert_awaited_once()
            self.assertEqual(register.await_args.args[2:4],('Ana Pérez',datetime(2027,1,5).date()))
            self.assertIn('titular',await say('Promesa de pago para el 5','b'))
            self.assertEqual(await say('Ana Perez','b'),'ok')
            self.assertIn('fecha',await say('Ana Perez promesa de pago','c'))
            self.assertIn('fecha',await say('05/01/2027 o 04/01/2027','c'))
            self.assertIn('cancelada',await say('cancelar','c'))
            self.assertIsNone(await say('05/01/2027','c'))
            await say('promesa de pago','d')
            await say('Ana Perez','d')
            self.assertIsNone(await say('05/01/2027','d',3601))
            self.assertEqual(register.await_count,2)

    async def test_promise_registration(self):
        from unittest.mock import patch
        today=datetime(2026,12,31,tzinfo=CARACAS)
        due=promise_limit(today.date())
        with tempfile.TemporaryDirectory() as d, patch('vps.rapidito_reply.datetime') as clock, patch('vps.rapidito_reply.promise_invoice',new_callable=AsyncMock) as find, patch('vps.rapidito_reply.service_state',new_callable=AsyncMock,return_value='activo') as state, patch('httpx.AsyncClient.post',new_callable=AsyncMock) as post:
            clock.now.return_value=today
            b=Billing(b'key','fake','v23.0',d+'/db')
            async def submit():
                return await register_promise(b,'584140000000','Ana Perez',due,today.date())
            find.return_value=(('99','13'),None)
            post.return_value=httpx.Response(201,json={'id_factura':99,'fecha_limite':'2027-01-05'})
            self.assertIn('05/01/2027',await submit())
            self.assertIn('Ya recibimos',await submit())
            post.assert_awaited_once()
            self.assertEqual(post.await_args.kwargs['json']['fecha_limite'],'2027-01-05')
            self.assertEqual(post.await_args.kwargs['json']['accion'],0)
            find.return_value=(('100','13'),None)
            post.return_value=httpx.Response(423)
            self.assertIn('restricción',await submit())
            find.return_value=(('101','13'),None)
            post.return_value=httpx.Response(200,json={'error':'invalid'})
            self.assertEqual(await submit(),REVIEW)
            find.return_value=(('102','13'),None)
            post.return_value=httpx.Response(201,json={'id_factura':102})
            state.side_effect=['suspendido','activo']
            self.assertIn('servicio está activo',await submit())
            self.assertEqual(post.await_args.kwargs['json']['accion'],1)
            self.assertEqual(post.await_args.kwargs['json']['id_factura'],102)
            find.return_value=(('103','13'),None)
            state.side_effect=['suspendido']
            post.return_value=httpx.Response(423)
            self.assertIn('restricción',await submit())
            state.side_effect=['cancelado']
            before=post.await_count
            self.assertEqual(await submit(),REVIEW)
            self.assertEqual(post.await_count,before)

    async def test_activation_verification(self):
        with patch('asyncio.sleep',new_callable=AsyncMock):
            suspended=dict(id_servicio=13,estado='Suspendido')
            active=dict(id_servicio=13,estado='Activo')
            get=AsyncMock(side_effect=[suspended,active])
            self.assertIn('está activo',await activation_note(get,'13'))
            get.assert_awaited_with('clientes/13/')
            for replies in [[suspended]*3,[dict(id_servicio=14,estado='Activo')],[httpx.ReadTimeout('timeout')]*3]:
                self.assertIn('Solicitamos',await activation_note(AsyncMock(side_effect=replies),'13'))

    async def test_fallbacks(self):
        with tempfile.TemporaryDirectory() as d, patch('httpx.AsyncClient.post',new_callable=AsyncMock) as post, patch('vps.rapidito_reply.portal',new_callable=AsyncMock) as bank:
            post.return_value=httpx.Response(200,request=httpx.Request('POST','https://example.invalid'))
            b=Billing(b'key','fake','v23.0',d+'/db')
            now=int(time.time())
            sender='584140000000'
            async def say(body):
                await b.process({'from':sender,'id':'test','type':'text','timestamp':str(now),'text':{'body':body}},None)
            await say('Hola')
            await say('Buenos días')
            post.assert_awaited_once()
            self.assertEqual(post.await_args.kwargs['json']['text']['body'],MENU)
            await say('Ya pagué')
            self.assertEqual(post.await_args.kwargs['json']['text']['body'],PAYMENT_GUIDE)
            key=hmac.digest(b.secret,sender.encode(),'sha256').hex()
            reserve(b.db,key,'mid','file',now)
            await say('No entiendo cómo mandar la referencia')
            self.assertEqual(post.await_args.kwargs['json']['text']['body'],READY)
            await say('Gracias')
            self.assertEqual(post.await_count,3)
            bank.assert_not_awaited()

    async def test_unreadable_image(self):
        with tempfile.TemporaryDirectory() as d, patch('httpx.AsyncClient.post',new_callable=AsyncMock) as post:
            post.return_value=httpx.Response(200,request=httpx.Request('POST','https://example.invalid'))
            b=Billing(b'key','fake','v23.0',d+'/db')
            async def route(req):
                return httpx.Response(200,json={'url':'https://lookaside.fbsbx.com/media','mime_type':'image/bmp'})
            async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as client:
                msg={'type':'image','image':{'id':'123'},'from':'584140000000','timestamp':str(int(time.time())),'id':'fake'}
                await b.process(msg,client)
                await b.process(msg,client)
            post.assert_awaited_once()
            self.assertIn('No pudimos leerlo automáticamente',post.await_args.kwargs['json']['text']['body'])

    def test_promotion_claims(self):
        for line in ['Pagué en promoción', 'Pague en la promo de 19$', 'Pronto pago', 'Pagué en la promoción de inicio por pronto pagos', 'Mi pago fue por la promoción']:
            self.assertEqual(promotion_lines(line),('', True))
        for line in ['¿Hay promoción?', 'Quiero pagar en promoción', 'No pagué en promoción', '17000.00', 'No es promoción', '¿Pagué en promoción?']:
            self.assertFalse(promotion_lines(line)[1])

    async def test_shared_channel_capture(self):
        for mode in ('caption','parts','promo','separate','with_data'):
            with tempfile.TemporaryDirectory() as d, patch('vps.rapidito_reply.portal',new_callable=AsyncMock,return_value='registered') as bank, patch('vps.rapidito_reply.send_notice',new_callable=AsyncMock) as notice, patch('vps.rapidito_cobros.read_media',return_value='Pago Movil exitoso Referencia 12345678 Monto Bs 1500,00'):
                b=Billing(b'key','fake','v23.0',d+'/db')
                Path(d+'/portal-key').write_bytes(b'a'*64)
                now=int(time.time())
                blob=b'fake'
                async def route(req):
                    if req.method=='POST': return httpx.Response(200,json={})
                    if req.url.host=='graph.facebook.com':
                        return httpx.Response(200,json=dict(url='https://lookaside.fbsbx.com/media',mime_type='image/png',sha256=hashlib.sha256(blob).hexdigest()))
                    return httpx.Response(200,content=blob)
                msg={'type':'image','image':{'id':'123','caption':{'caption':BODY,'promo':'Pagué en promoción'}.get(mode,'')},'from':'584140000000','timestamp':str(now-10),'id':'image'}
                async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as c:
                    await b.process(msg,c)
                    if mode in ('promo','separate','with_data'):
                        if mode=='separate':
                            await b.process(dict(msg,type='text',text={'body':'Pagué en promoción'}),None)
                        bank.assert_not_awaited()
                        text=BODY.replace('1234.50','17000.00')
                        if mode=='with_data': text+='\nPagué en la promoción de pronto pago'
                        await b.process(dict(msg,type='text',text={'body':text}),None)
                        self.assertTrue(bank.await_args.args[0]['early_payment'])
                    if mode=='parts':
                        for i,part in enumerate(['Titular: Cliente Prueba','01/01/2026','Banco de Venezuela','1234.50','123456','04120000000']):
                            bank.assert_not_awaited()
                            await b.process(dict(msg,type='text',timestamp=str(now-9+i),id=str(i),text={'body':part}),None)
                    await b.process(msg,c)
                bank.assert_awaited_once()
                self.assertEqual(bank.await_args.args[0]['reference'],'123456')
                self.assertEqual(notice.await_args.args[-1],RESULTS['registered'])

    async def test_sender_order(self):
        calls=[]
        async def work(msg):
            if msg['id']==1: await asyncio.sleep(.02)
            calls.append(msg['id'])
        b=Billing(b'key','fake','v23.0',':memory:')
        b.worker=work
        for i in [1,2,3]: b.submit({'from':'test','id':i})
        await asyncio.gather(*b.tasks)
        self.assertEqual(calls,[1,2,3])
        self.assertFalse(b.pending)

    def test_recognize(self):
        day=datetime(2026,12,24).date()
        sample="""PagomóvilBDV Comercios
        23.724,16 Bs
        Fecha: 14/12/2026
        Operación: 001234005678
        Origen: 0102****1234
        Destino: 04120000000
        Banco: 0134 - BANESCO"""
        expected={'date':'2026-12-14','bank':'0102','reference':'005678','amount':'23724.16'}
        self.assertEqual(read_fields(sample,day),expected)
        self.assertEqual(read_fields(sample.replace('23.724,16','23,724.16'),day),expected)
        self.assertNotIn('amount',read_fields(sample+'\nMonto Bs 23.800,99',day))
        self.assertNotIn('bank',read_fields('Banco receptor: Banesco\nDestino: 0134',day))
        self.assertNotIn('date',read_fields('31/02/2026',day))
        self.assertNotIn('reference',read_fields('Referencia 123456\nReferencia 234567',day))
        self.assertIn('referencia',prompt({k:v for k,v in expected.items() if k!='reference'}))
        self.assertNotIn('Banco',prompt(expected))
        self.assertEqual(read_fields('Banco emisor: BANESCO BANCO UNIVERSAL\nBanco receptor: Mercantil',day),{'bank':'0134'})
        self.assertEqual(short_reply('Buenas tardes',day),{})
        self.assertEqual(short_reply('Ana Díaz 0412-0000000',day),{'holder':'Ana Díaz','phone':'584120000000'})

    async def test_two_data(self):
        for parts in [('Ana Díaz\n04120000000',),('Ana Díaz','04120000000'),('04120000000','Ana Díaz')]:
            with tempfile.TemporaryDirectory() as d, patch('vps.rapidito_reply.portal',new_callable=AsyncMock,return_value='registered') as bank, patch('vps.rapidito_reply.send_notice',new_callable=AsyncMock):
                b=Billing(b'key','fake','v23.0',d+'/db')
                Path(d+'/portal-key').write_bytes(b'a'*64)
                now=int(time.time())
                msg={'id':'mid','from':'584140000000','timestamp':str(now),'type':'image','image':{}}
                c=AsyncMock()
                c.post.return_value=httpx.Response(200,request=httpx.Request('POST','https://example.invalid'))
                await b.capture(msg,'PagoMovilBDV 23.724,16 Bs\nFecha 14/12/2025\nOperación 001234005678\nPromoción', 'file', c)
                request=c.post.await_args.kwargs['json']['text']['body']
                for key in ('Monto','Fecha','Banco','referencia'):
                    self.assertNotIn(key,request)
                for text in parts:
                    bank.assert_not_awaited()
                    await b.process(dict(msg,type='text',text={'body':text}),None)
                await b.process(dict(msg,type='text',text={'body':parts[-1]}),None)
                bank.assert_awaited_once()
                data=bank.await_args.args[0]
                self.assertNotIn('early_payment',data)
                self.assertNotIn('_ocr',data)
                self.assertEqual(data['phone'],'584120000000')
                self.assertEqual(data['reference'],'005678')
