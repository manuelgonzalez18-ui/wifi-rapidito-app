<?php
// Isolate all writes, even if the test runs next to a production audit file.
$root = sys_get_temp_dir() . '/rapidito-test-' . bin2hex(random_bytes(8));
mkdir($root . '/public', 0700, true);
copy(__DIR__.'/../public/payment_audit_lib.php', $root.'/public/payment_audit_lib.php');
require $root.'/public/payment_audit_lib.php';
require __DIR__.'/../public/crm_payment_lib.php';
$count = 0;
function check($ok) {
    global $count;
    if (!$ok) throw new Exception('Failed test ' . ($count + 1));
    ++$count;
}
function rejects($fn) {
    try { $fn(); } catch (DomainException $e) { check(true); return; }
    check(false);
}
foreach (glob(__DIR__.'/../public/*.php') as $file) {
    if (in_array(basename($file), ['validated_payments.php','proxy_payments.php','banesco_api.php','crm_staff.php','crm_inbox.php'])) {
        token_get_all(file_get_contents($file), TOKEN_PARSE);
    }
}
$input = ['chat'=>'https://wifirapidito.crminbox.io/chat/100', 'event'=>'example-1',
    'holder'=>'Cliente Prueba','invoice'=>'000123','service'=>'99','date'=>'2025-03-11',
    'bank'=>'0102','phone'=>'04120000000','reference'=>'001234','amount'=>'1234,56'];
$f = crmFields($input);
check($f['phone'] === '584120000000' && $f['amount'] === '1234.56' && $f['invoice'] === '123');
foreach (['chat'=>'https://example.org/chat/10','phone'=>'12','amount'=>'0','date'=>'2025-02-30','service'=>'00','bank'=>'1234','reference'=>'123'] as $k=>$v) {
    rejects(fn()=>crmFields([$k=>$v]+$input));
}
check(crmReceive($input));
check(!crmReceive($input));
$items = crmInbox();
check(count($items) === 1 && $items[0]['invoice'] === '123');
crmDismiss($input['chat'], $items[0]['event']);
check(!crmInbox() && !crmReceive($input));
$bank = ['success'=>true, 'date'=>'2025-03-11T10:20:00', 'amount'=>1234.56,'confirmedReference'=>'999001234'];
check(crmVerifyCredit($f,$bank) === '999001234');
foreach (['success'=>false, 'amount'=>1234.57,'date'=>'2025-03-10','confirmedReference'=>'','confirmedReference2'=>'123456'] as $k=>$v) {
    rejects(fn()=>crmVerifyCredit($f,[rtrim($k,'2')=>$v]+$bank));
}
$raw = ['estado'=>'Pendiente de pago','total'=>25];
$norm = ['invoice_id'=>'123','service_id'=>'99','client_name'=>'Cliente Prueba','client_id'=>'21','username'=>'prueba'];
check(crmInvoice($f,$raw,$norm)['total'] === '25');
rejects(fn()=>crmInvoice($f,['total'=>0]+$raw,$norm));
rejects(fn()=>crmInvoice($f,['estado'=>'Pagada']+$raw,$norm));
rejects(fn()=>crmInvoice($f,$raw,['service_id'=>'98']+$norm));
rejects(fn()=>crmInvoice($f,$raw,['client_name'=>'Otro']+$norm));
check(crmPending('123',[['id_factura'=>'00123']]) && !crmPending('123',[['id'=>234]]));
$ticket = ['token'=>'once','expires'=>123];
check(crmTicket($ticket,'once',122) === $ticket);
rejects(fn()=>crmTicket($ticket,'once',123));
rejects(fn()=>crmTicket($ticket,'bad',122));
rejects(fn()=>crmTicket(null,'once',100));
reserveVerifiedTransfer('123','999001234',$f['date'],'crminbox');
rejects(fn()=>reserveVerifiedTransfer('00123','445566',$f['date'],'portal'));
rejects(fn()=>reserveVerifiedTransfer('234','001234',$f['date'],'portal'));
check(appendPaymentAudit(['invoice_id'=>'333','reference'=>'112233','source'=>'whatsapp_bot','payment_date'=>$f['date']]));
rejects(fn()=>reserveVerifiedTransfer('456','112233',$f['date'],'crminbox'));
echo "$count checks passed\n";
