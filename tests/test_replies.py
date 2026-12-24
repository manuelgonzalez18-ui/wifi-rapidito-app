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
        with tempfile.TemporaryDirectory() as d, patch('vps.rapidito_reply.portal',new_callable=AsyncMock,return_value='submitted') as fake:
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
            for word in ['comprobante','titular','Fecha','banco','Teléfono','23724.16','6 dígitos']:
                self.assertIn(word,PAYMENT_GUIDE)
            collect_mock.assert_not_called()
