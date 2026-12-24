<?php
ini_set('display_errors','0');
umask(0077);
require_once __DIR__ . '/payment_audit_lib.php';
require_once __DIR__ . '/crm_payment_lib.php';
header('Cache-Control: no-store');
header('Content-Type: application/json');
$key = (string)getenv('RAPIDITO_CRM_WEBHOOK_KEY');
if (!function_exists('rapiditoCrmEnabled') || !rapiditoCrmEnabled() || strlen($key) < 32 ||
    empty($_SERVER['HTTPS']) || $_SERVER['HTTPS'] === 'off' ||
    $_SERVER['REQUEST_METHOD'] !== 'POST' ||
    !hash_equals($key, $_SERVER['HTTP_X_RAPIDITO_KEY'] ?? '')) {
    http_response_code(403);
    exit;
}
try {
    $raw = file_get_contents('php://input', false, null, 0, 8193);
    $body = json_decode($raw, true);
    crmCheck(strlen($raw) <= 8192 && is_array($body), 'JSON inválido.');
    $added = crmReceive($body);
    http_response_code($added ? 202 : 200);
    $state=$added?'queued':'duplicate';
    if($added && isset($body['sender'],$body['holder'],$body['date'],$body['bank'],$body['phone'],$body['amount'],$body['reference'])){
        try {
            define('RAPIDITO_STAFF_CRM',true);
            require_once __DIR__.'/proxy_payments.php';
            require_once __DIR__.'/banesco_api.php';
            require_once paymentAuditPrivateDir().'/wa-service.php';
            crmCheck(BANESCO_ENV==='PROD' && function_exists('mb_strtolower'),'config');
            $credit=static function($f){
                return waCredit(BanescoAPI::checkTransaction($f['reference'],[
                    'paymentDate'=>$f['date'],'amount'=>(float)$f['amount'],
                    'bankId'=>$f['bank'],'phoneNum'=>$f['phone']]));
            };
            $state=crmAutoRegister($body,'crmReadPaymentData',$credit,'reserveVerifiedTransfer',
                'registrarPagoAutorizado','appendPaymentAudit');
            if($state==='registered')crmDismiss($body['chat'],hash('sha256',$body['event']));
        }catch(Throwable $e){$state='review';}
    }
    echo json_encode(['queued'=>$added && $state!=='registered','state'=>$state]);
} catch (DomainException $e) {
    http_response_code(422);
    echo json_encode(['error'=>$e->getMessage()]);
} catch (Throwable $e) {
    http_response_code(503);
}

function crmReadPaymentData($path) {
    $rate=in_array($path,['https://ve.dolarapi.com/v1/dolares/oficial','https://ve.dolarapi.com/v1/historicos/dolares/oficial'],true);
    crmCheck($rate || preg_match('~^(?:clientes/\?limit=300&offset=\d+|clientes/\d+/(?:saldo/)?|facturas/\d+/)$~D',$path),'path');
    $ch=curl_init($rate?$path:rtrim(WISPHUB_API_URL,'/').'/'.$path);
    curl_setopt_array($ch,[CURLOPT_RETURNTRANSFER=>true,CURLOPT_TIMEOUT=>14,
        CURLOPT_HTTPHEADER=>$rate?[]:['Authorization: Api-Key '.WISPHUB_TOKEN,'Accept: application/json']]);
    $data=json_decode(curl_exec($ch),true);
    crmCheck(curl_getinfo($ch,CURLINFO_HTTP_CODE)===200 && is_array($data),'query');
    return $data;
}
