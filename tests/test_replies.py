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
