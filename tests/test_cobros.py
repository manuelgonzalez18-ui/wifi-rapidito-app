import unittest, asyncio, tempfile, io
from PIL import Image, ImageDraw, ImageFont
from vps.rapidito_cobros import *

sample="Pago Movil exitoso\nReferencia 12345678\nMonto Bs 1500,00"
class Test(unittest.IsolatedAsyncioTestCase):
    def test_bdv_ocr_damaged(self):
        header = "Comprobante de operaci6n Pagom6vilBDV Comercios "
        labels = "Fecha: Origen: Destino: Banco: Concepto:"
        sample = header + "1.250,00 Bs " + labels
        self.assertTrue(receipt(sample))
        for status in ("pendiente", "fallida", "rechazado", "anulada", "reversado"):
            self.assertFalse(receipt(sample + " " + status))
        self.assertFalse(receipt(header + labels))
        self.assertFalse(receipt(header + "1.250,00 Bs Fecha: Banco:"))
        self.assertFalse(receipt("1.250,00 Bs " + labels))

    def test_bdv(self):
        lines = ["Comprobante de operación", "PagomóvilBDV Comercios",
                 "1.250,00 Bs", "Fecha:                 01/01/2026",
                 "Operación:           00123456789", "Banco:                 BANESCO"]
        self.assertTrue(receipt("\n".join(lines)))
        for label in ["PagomovilBDV", "Pago móvil BDV", "Pagomóvil"]:
            self.assertTrue(receipt(label+"\n1.250,00 Bs\nOperación: 00123456789"))
        for line in ["pendiente", "pago rechazado", "operación fallida"]:
            self.assertFalse(receipt("\n".join(lines+[line])))
        self.assertFalse(receipt("PagomóvilBDV Comercios 1.250,00 Bs"))
        self.assertFalse(receipt("PagomóvilBDV Comercios Operación: 00123456789"))
        img=Image.new("RGB",(720,1600),"white")
        for n,line in enumerate(lines):
            ImageDraw.Draw(img).text((45,80+n*115),line,font=ImageFont.truetype("DejaVuSans.ttf",36),fill="black")
        f=io.BytesIO()
        img.save(f,format="JPEG")
        self.assertTrue(receipt(read_media(f.getvalue(),"image/jpeg")))
    def test_subscription(self):
        from vps.subscribe_cobros import run
        apps={"primary":["assistant"],WABA:["crm"]}
        def handle(req):
            account,route=req.url.path.strip("/").split("/")
            if route=="phone_numbers":
                return httpx.Response(200,json={"data":[dict(id=PHONE,display_phone_number="+58 424-2189621")]})
            if req.method=="POST":
                self.assertEqual(account,WABA)
                apps[account].append("assistant")
                return httpx.Response(200,json={"success":True})
            return httpx.Response(200,json={"data":[{"whatsapp_business_api_data":{"id":a}} for a in apps[account]]})
        with httpx.Client(transport=httpx.MockTransport(handle),base_url="https://example.invalid") as client:
            run(client,"primary")
            self.assertEqual(apps[WABA],["crm"])
            run(client,"primary",True)
            run(client,"primary",True)
            self.assertEqual(apps[WABA],["crm","assistant"])
    def test_receipt(self):
        self.assertTrue(receipt(sample))
        for fail in ["pendiente","rechazado","reversado","error","no se realizo"]:
            self.assertFalse(receipt(sample+" "+fail))
        self.assertFalse(receipt("Pago movil Monto Bs 1500"))
        self.assertFalse(receipt("Referencia 12345678 Monto Bs 150"))
        self.assertFalse(read_media(b"fake","application/pdf"))
        from reportlab.pdfgen import canvas
        f=io.BytesIO()
        pdf=canvas.Canvas(f)
        for i,line in enumerate(sample.splitlines()):
            pdf.drawString(20,720-25*i,line)
        pdf.save()
        self.assertTrue(receipt(read_media(f.getvalue(),"application/pdf")))
    async def test_send(self):
        img=Image.new("RGB",(900,320),"white")
        ImageDraw.Draw(img).multiline_text((25,20),sample,font=ImageFont.truetype("DejaVuSans.ttf",48),fill="black",spacing=20)
        f=io.BytesIO()
        img.save(f,format="PNG")
        blob=f.getvalue()
        sent=[]
        def handle(req):
            if req.method=="POST":
                self.assertEqual(req.url.path,"/v23.0/"+PHONE+"/messages")
                sent.append(json.loads(req.content))
                return httpx.Response(200,json={})
            if req.url.host=="graph.facebook.com":
                return httpx.Response(200,json=dict(url="https://lookaside.fbsbx.com/media",mime_type="image/png",sha256=hashlib.sha256(blob).hexdigest()))
            return httpx.Response(200,content=blob)
        with tempfile.TemporaryDirectory() as d:
            b=Billing(b'test','test','v23.0',d+'/db')
            m={"type":"image","from":"580000000000","timestamp":str(int(time.time())),"id":"fake","image":{"id":"123"}}
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as c:
                await asyncio.gather(b.process(m,c),b.process(m,c))
                await b.process(dict(m,id="fake2"),c)
        self.assertEqual(len(sent),1)
        body=sent[0]["text"]["body"]
        self.assertIn("titular",body)
        self.assertIn("Teléfono",body)
        self.assertNotIn("Monto exacto",body)
        self.assertNotIn("referencia",body)
    async def test_route(self):
        q,regular,status=[],[],[]
        b=Billing(b'test','test','v23.0',':memory:')
        b.submit=q.append
        async def app(scope,receive,send):
            regular.extend(json.loads((await receive())["body"])["entry"])
        wrapper=route(app,b,'primary','merchant')
        def entry(w,p):
            return {"id":w,"changes":[{"field":"messages","value":{"metadata":{"phone_number_id":p},"messages":[{"type":"image"},{"type":"text"}]}}]}
        x,y=entry(WABA,PHONE),entry("merchant","primary")
        async def request(entries,secret=b'test'):
            data=json.dumps({"object":"whatsapp_business_account","entry":entries}).encode()
            async def receive():return {"type":"http.request","body":data}
            async def send(event):
                if 'status' in event: status.append(event["status"])
            await wrapper(dict(type='http',method='POST',path='/webhook',headers=[(b'x-hub-signature-256',b'sha256='+hmac.new(secret,data,'sha256').hexdigest().encode())]),receive,send)
        await request([x],b'bad')
        self.assertEqual(status,[403])
        await request([entry(WABA,"wrong"),entry("merchant",PHONE)])
        self.assertFalse(q or regular)
        await request([x,y])
        self.assertEqual(q,[{"type":"image"},{"type":"text"}])
        self.assertEqual(regular,[y])
        await request([y])
        self.assertEqual(regular,[y,y])
        await request([x])
        self.assertEqual(len(q),4)
        self.assertEqual(len(regular),2)
if __name__=='__main__':unittest.main()

class ReceiptFormats(unittest.TestCase):
    def test_intake(self):
        for text in (
            "Recibo Número de referencia 000123456 Celular de origen Celular de destino Monto de la operación Bs. 1.242,50",
            "Resultado Número de Referencia 123456 Teléfono pagador Teléfono receptor Banco destino Monto: 1.200,00",
            "Enviar TPago Mercantil Beneficiario Referencia 123456 Monto (Bs.) 1.300,00",
        ):
            self.assertTrue(receipt(text))
            for status in ("pendiente", "rechazada", "no exitosa", "no se pudo completar", "reversado"):
                self.assertFalse(receipt(text + " " + status))
        self.assertFalse(receipt("Recibo referencia 123456 Monto Bs 1500,00"))

    def test_sparse_retry(self):
        from unittest.mock import patch
        def result(s):
            return subprocess.CompletedProcess([],0,s.encode())
        with patch("subprocess.run",side_effect=[result("ilegible"), result(sample)]) as run:
            self.assertEqual(read_media(b"\xff\xd8\xff","image/jpeg"),sample)
            self.assertEqual(run.call_args.args[0][-1],"11")
        with patch("subprocess.run",return_value=result(sample+" pendiente")) as run:
            self.assertFalse(receipt(read_media(b"\xff\xd8\xff","image/jpeg")))
            run.assert_called_once()
