<?php
ini_set('display_errors','0');
header('Content-Type: application/json');
header('Cache-Control: no-store');
function waFinish($state,$code=200) {
    http_response_code($code);
    echo json_encode(['state'=>$state]);
    exit;
}
$private=dirname(__DIR__).'/.wifi-rapidito-private';
$raw=file_get_contents('php://input',false,null,0,2049);
$key=trim((string)@file_get_contents("$private/wa-key"));
if ($_SERVER['REQUEST_METHOD']!=='POST' || empty($_SERVER['HTTPS']) || $_SERVER['HTTPS']==='off'
    || strlen($raw)>2048 || strlen($key)!==64
    || !hash_equals(hash_hmac('sha256',$raw,$key),$_SERVER['HTTP_X_RAPIDITO_SIGNATURE']??'')) waFinish('denied',403);
unset($key);
$input=json_decode($raw,true);
if(!is_array($input) || !is_int($input['ts']??null) || abs(time()-$input['ts'])>120
    || !preg_match('/^[a-f0-9]{40}$/D',$input['nonce']??'')) waFinish('denied',403);
umask(0077);
$reserved=false;
try {
    define('RAPIDITO_STAFF_CRM',true);
    require_once __DIR__.'/proxy_payments.php';
    require_once __DIR__.'/crm_payment_lib.php';
    require_once __DIR__.'/banesco_api.php';
    require_once "$private/wa-service.php";
    crmCheck(BANESCO_ENV==='PROD' && rapiditoCrmEnabled() && function_exists('mb_strtolower'),'config');
    if(($input['probe']??false)===true) {
        getR('clientes/?limit=1');
        getR('https://ve.dolarapi.com/v1/dolares/oficial');
        waFinish('ready');
    }
    $nonceFile="$private/wa-nonce-".$input['nonce'];
    $handle=@fopen($nonceFile,'x');
    crmCheck((bool)$handle,'replay');
    fclose($handle);
    foreach(glob("$private/wa-nonce-*") as $n) if(filemtime($n)<time()-600) @unlink($n);
    $credit=static function($f) {
        $result=BanescoAPI::checkTransaction($f['reference'],['paymentDate'=>$f['date'],
            'amount'=>(float)$f['amount'],'bankId'=>$f['bank'],'phoneNum'=>$f['phone']]);
        return waCredit($result);
    };
    $reserve=static function(...$args) use (&$reserved) {
        reserveVerifiedTransfer(...$args);
        $reserved=true;
    };
    waFinish(waRegister($input,'getR',$credit,$reserve,'registrarPagoAutorizado','appendPaymentAudit'));
} catch(Throwable $e) {
    waFinish($reserved?'reserved':'review');
}
function getR($path) {
 $ch=curl_init(str_starts_with($path,'https:')?$path:rtrim(WISPHUB_API_URL,'/').'/'.$path);
 curl_setopt_array($ch,[CURLOPT_RETURNTRANSFER=>true,CURLOPT_TIMEOUT=>14,CURLOPT_HTTPHEADER=>str_starts_with($path,'https:')?[]:['Authorization: Api-Key '.WISPHUB_TOKEN,'Accept: application/json']]);
 $r=json_decode(curl_exec($ch),true);
 if(curl_getinfo($ch,CURLINFO_HTTP_CODE)!==200 || !is_array($r)) throw new RuntimeException('query failed');
 return $r;
}
