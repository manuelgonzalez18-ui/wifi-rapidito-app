// Run from repository root with @php-wasm/node and @php-wasm/universal installed.
// Only virtual files are modified. Neither external service receives requests.
import { loadNodeRuntime } from '@php-wasm/node';
import { PHP } from '@php-wasm/universal';
import fs from 'node:fs';
import assert from 'node:assert/strict';

const php = new PHP(await loadNodeRuntime('8.3', { emscriptenOptions: { processId: 42 } }));
php.mkdir('/public');
for (const name of ['crm_payment_lib', 'crm_inbox', 'crm_staff', 'payment_audit_lib', 'validated_payments', 'proxy_payments']) {
    let code = fs.readFileSync('public/' + name + '.php', 'utf8');
    if (name === 'validated_payments') {
        code = code.replace(/function vpFetchJson[\s\S]*?function vpFetchPaginated/, `
function vpFetchJson($url) {
    $invoice = ['id_factura'=>123,'id_servicio'=>99,'cliente'=>['nombre'=>'Cliente Prueba'],
        'estado'=>'Pendiente de pago','total'=>25];
    return ['ok'=>true,'data'=>str_ends_with($url,'saldo/') ? ['facturas'=>[$invoice]] : $invoice];
}
function vpFetchPaginated`);
    }
    if (name === 'proxy_payments') {
        code = code.replace(/\$ch = curl_init[\s\S]*?\$data = json_decode\(\(string\)\$response, true\);/, `
file_put_contents('/posted', $jsonPayload . "\\n", FILE_APPEND);
$httpCode = 200;
$data = ['task_id'=>'mock'];
`);
        assert.ok(code.includes("file_put_contents('/posted'"));
    }
    php.writeFile('/public/' + name + '.php', code);
}
php.writeFile('/public/config_wisphub.php', "<?php define('WISPHUB_API_URL','https://example.invalid');");
php.writeFile('/public/banesco_api.php', `<?php
define('BANESCO_ENV','PROD');
class BanescoAPI {
    static function checkTransaction($ref, $options) {
        return ['success'=>true,'confirmedReference'=>'000123456','date'=>'2025-01-02','amount'=>1234.56];
    }
}`);
php.writeFile('/entry.php', `<?php
putenv('RAPIDITO_CRM_ENABLED=1');
$_SERVER['HTTPS']='on';
$_SERVER['HTTP_HOST']='example.invalid';
session_id('testsession');
require '/public/validated_payments.php';`);
async function login(permission) {
    await php.run({code:`<?php session_name('wifi_rapidito_staff'); session_id('testsession'); session_start();
        $_SESSION = ['staff_authenticated'=>true,'staff_permissions'=>['${permission}']]; session_write_close();`});
}
async function post(data, status, origin = 'https://example.invalid') {
    const r = await php.run({scriptPath:'/entry.php', method:'POST',
        headers:{origin, 'content-type':'application/json','x-rapidito-crm':'1'}, body:new TextEncoder().encode(JSON.stringify(data))});
    assert.equal(r.httpStatusCode,status,r.text + r.errors);
    return JSON.parse(r.text);
}
const input = { action:'validate', chat:'https://wifirapidito.crminbox.io/chat/1', holder:'Cliente Prueba',
    invoice:'123', service:'99', bank:'0102', phone:'04120000000', reference:'123456', amount:'1234.56', date:'2025-01-02' };
php.writeFile('/inbox.php', `<?php
putenv('RAPIDITO_CRM_ENABLED=1');
putenv('RAPIDITO_CRM_WEBHOOK_KEY=' . str_repeat('x', 32));
$_SERVER['HTTPS']='on';
require '/public/crm_inbox.php';`);
async function receive(key, expected) {
    const response = await php.run({scriptPath:'/inbox.php',method:'POST',
        headers:{'x-rapidito-key':key,'content-type':'application/json'},
        body:new TextEncoder().encode(JSON.stringify({...input,event:'mock1'}))});
    assert.equal(response.httpStatusCode, expected);
}
await receive('invalid',403);
await receive('x'.repeat(32),202);
await receive('x'.repeat(32),200);
await post(input,401);
await login('support');
await post(input,403);
await login('finance');
await post(input,403,'https://other.invalid');
await post({...input, amount:'1.00'},409);
const {items} = await post({action:'inbox'},200);
assert.equal(items.length,1);
const {token} = await post({...input,event:items[0].event},200);
assert.ok(token);
assert.equal(php.fileExists('/posted'),false);
await post({action:'register',token,amount:'1',invoice:'234'},200);
await post({action:'register',token},409);
assert.deepEqual((await post({action:'inbox'},200)).items, []);
const next = await post(input,200);
await post({action:'register',token:next.token},409);
const payload = JSON.parse(php.readFileAsText('/posted'));
assert.equal(payload.total_cobrado,1234.56);
assert.equal(payload.accion,1);
assert.equal(payload.forma_pago,16749);
const audit = JSON.parse(php.readFileAsText('/.wifi-rapidito-private/payment-audit.jsonl'));
assert.equal(audit.invoice_id,'123');
assert.equal(audit.source,'crminbox');
console.log('CRM simulated flow passed');
process.exit(0);
