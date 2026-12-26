<?php
// Private library. All balances and account identifiers are sourced from WispHub.
function waName($raw) {
    $name=mb_strtolower(trim(preg_replace('/\s+/u',' ',(string)$raw)),'UTF-8');
    // Accept accent differences, but keep ñ distinct from n.
    return strtr(str_replace(["\u{0301}","\u{0308}"],'', $name),
        ['á'=>'a','é'=>'e','í'=>'i','ó'=>'o','ú'=>'u','ü'=>'u']);
}

function waFind($holder,$fetch) {
    $target=waName($holder);
    crmCheck(preg_match("/^\\p{L}+(?:[ '-]\\p{L}+)+$/uD",$target),'holder');
    $seen=[];
    $found=null;
    $count=null;
    // A filtered search can omit accent variants or hide a namesake.
    for ($page=0;$page<40;$page++) {
        $offset=count($seen);
        $list=$fetch('clientes/?limit=300&offset='.$offset);
        $count ??= $list['count']??null;
        crmCheck(is_int($count) && $count>0 && ($list['count']??null)===$count
            && is_array($list['results']??null) && count($list['results'])>0,'directory');
        foreach ($list['results'] as $row) {
            $id=(string)($row['id_servicio']??'');
            crmCheck(preg_match('/^[1-9][0-9]{0,14}$/D',$id) && !isset($seen[$id])
                && array_key_exists('nombre',$row),'directory');
            $seen[$id]=true;
            if(waName($row['nombre'])!==$target)continue;
            crmCheck($found===null,'ambiguous');
            $found=$id;
        }
        if(count($seen)===$count && empty($list['next'])){
            crmCheck($found!==null,'not_found');
            return $found;
        }
        crmCheck(count($seen)<$count && !empty($list['next']),'directory');
    }
    throw new DomainException('directory');
}
// Historical effective dates, in Caracas. Never substitute a future quote.
function waDay($day) {
    $tz=new DateTimeZone('America/Caracas');
    $date=DateTimeImmutable::createFromFormat('!Y-m-d',$day,$tz);
    crmCheck($date && $date->format('Y-m-d')===$day,'rate or amount');
    return $date;
}

function waRate($day,$history) {
    $paid=waDay($day);
    crmCheck($paid<=new DateTimeImmutable('today',$paid->getTimezone())
        && is_array($history) && array_is_list($history),'rate or amount');
    $rates=[];
    $next=null;
    foreach ($history as $row) {
        if (($row['fuente']??null)!=='oficial') continue;
        $date=$row['fecha']??'';
        waDay($date);
        if ($date>$day) {
            if ($next===null || $date<$next) $next=$date;
            continue;
        }
        crmCheck(!isset($rates[$date]),'rate or amount');
        $rates[$date]=$row['promedio']??false;
    }
    crmCheck(count($rates)>0,'rate or amount');
    $effective=max(array_keys($rates));
    // Carry a published rate over a bounded closure only between known quotes.
    crmCheck($effective===$day || ($next!==null &&
        waDay($effective)->diff(waDay($next))->days<=7),'rate or amount');
    $raw=(string)$rates[$effective];
    crmCheck(preg_match('/^[0-9]{1,7}(?:[.][0-9]{1,4})?$/D',$raw),'rate or amount');
    [$whole,$part]=array_pad(explode('.',$raw),2,'');
    $units=(int)$whole*10000+(int)str_pad($part,4,'0');
    crmCheck($units>0,'rate or amount');
    return $units;
}

function waCheckMonthly($day,$amount,$fetch) {
    $rate=waRate($day,$fetch('https://ve.dolarapi.com/v1/historicos/dolares/oficial'));
    // Compare at full rate precision, rounding each inclusive boundary to centimos.
    $cents=(int)str_replace('.','',$amount);
    $min=intdiv($rate*25*99+5000,10000);
    $max=intdiv($rate*25*101+5000,10000);
    crmCheck($cents>0 && $cents>=$min && $cents<=$max,'rate or amount');
}

function waDue($id,$holder,$fetch,$day,$promo) {
    $rows=$fetch("clientes/$id/saldo/")['facturas']??[];
    crmCheck(count($rows)===1 && is_numeric($rows[0]['total']) && in_array((float)$rows[0]['total'],$promo?[0.0,19.0,25.0]:[0.0,25.0],true),'balance');
    $invoice=(string)$rows[0]['id'];
    crmCheck(preg_match('/^[1-9][0-9]{0,14}$/D',$invoice),'invoice');
    $f=$fetch("facturas/$invoice/");
    $c=$f['cliente'];
    crmCheck((string)$f['id_factura']===$invoice && count($f['articulos'])===1
        && (string)$f['articulos'][0]['servicio']['id_servicio']===$id
        && waName($holder)===waName($c['nombre'])
        && !empty($c['usuario']) && empty($f['referencia']) && empty($f['pagos']) && empty($f['id_pago'])
        && is_numeric($f['total']) && (float)$f['total']===(float)$rows[0]['total']
        && waDay(substr($f['fecha_emision']??'',0,10))<=waDay($day)
        && empty($f['fecha_pago'])
        && empty($f['forma_pago']) && is_numeric($f['total_cobrado']??0)
        && in_array((float)($f['total_cobrado']??0),[0.0,(float)$f['total']],true)
        && in_array(strtolower(trim((string)$f['estado'])),['pendiente de pago','pendiente','1'],true),'invoice mismatch');
    return [$invoice,$c['usuario'],$c['nombre'],(float)$f['total'],$f['fecha_emision']];
}
function waRegister(...$args) {
    try {
        $state=waProcess(...$args);
        waTrace($state);
        return $state;
    } catch (Throwable $e) {
        $reason=$e->getMessage();
        waTrace(in_array($reason,['holder','directory','not_found','ambiguous','balance','invoice mismatch',
            'rate or amount','promotion','changed','bank','bank details','ambiguous credit','audit'],true)
            ? $reason : 'review');
        throw $e;
    }
}
function waTrace($code) {
    if(defined('RAPIDITO_STAFF_CRM') && function_exists('paymentAuditPrivateDir')) {
        @file_put_contents(paymentAuditPrivateDir().'/wa-stages.log',time().' '.$code.PHP_EOL,FILE_APPEND|LOCK_EX);
    }
}
function waProcess($data,$fetch,$credit,$reserve,$register,$audit) {
    $sender=$data['sender'];
    crmCheck(preg_match('/^584[0-9]{9}$/D',$sender) && preg_match('/^[0-9]{6}$/D',$data['reference'])
        && preg_match('/^[0-9]{1,10}\.[0-9]{2}$/D',$data['amount']),'format');
    $fields=array_intersect_key($data,array_flip(['holder','phone','date','amount','reference','bank']));
    crmCheck(count($fields)===6 && preg_match('/^584[0-9]{9}$/D',$fields['phone'])
        && preg_match('/^0[0-9]{3}$/D',$fields['bank']) && strlen($fields['holder'])<=120
        && trim($fields['holder'])!=='','invalid');
    $promo=$data['early_payment']??false;
    crmCheck(is_bool($promo),'promotion');
    if ($promo) {
        $tz=new DateTimeZone('America/Caracas');
        crmCheck(waDay($fields['date'])<=new DateTimeImmutable('today',$tz)
            && (int)str_replace('.','',$fields['amount'])>=1700000,'promotion');
    } else {
        waCheckMonthly($fields['date'],$fields['amount'],$fetch);
    }
    $usd=$promo?'19.00':'25.00';
    $sid=waFind($fields['holder'],$fetch);
    $before=waDue($sid,$fields['holder'],$fetch,$fields['date'],$promo);
    [$invoice,$user,$name]=$before;
    waTrace('invoice_ok');
    $ref=crmVerifyCredit($fields,$credit($fields));
    waTrace('bank_ok');
    crmCheck(waDue($sid,$fields['holder'],$fetch,$fields['date'],$promo)===$before,'changed');
    $reserve($invoice,$ref,$fields['date'],'whatsapp_bot');
    $result=$register($invoice,$fields['reference'],$fields['date'],16749,$usd,$user);
    crmCheck(($result['success']??false)===true,'unconfirmed');
    $status='submitted';
    for($i=0;$i<3;$i++) {
        try {
            $f=$fetch("facturas/$invoice/");
            $service=$fetch("clientes/$sid/");
            if(strtolower((string)$f['estado'])==='pagada' && strtolower((string)$service['estado'])==='activo'
               && (string)$service['id_servicio']===$sid && (string)$f['id_factura']===$invoice
               && is_numeric($f['total_cobrado']??null) && (float)$f['total_cobrado']===(float)$usd
               && str_ends_with((string)$f['referencia'],$fields['reference'])) {
                $status='registered';
                break;
            }
        } catch(Throwable $e) { break; }
        if($i<2) sleep(2);
    }
    crmCheck($audit(['source'=>'whatsapp_bot','invoice_id'=>$invoice,'service_id'=>$sid,
        'client_name'=>$name,'username'=>$user,'amount'=>$fields['amount'],'currency'=>'VES',
        'bank_id'=>$fields['bank'],'payer_phone'=>$fields['phone'],'payment_date'=>$fields['date'],
        'reference'=>$fields['reference'],'banesco_reference'=>$ref,'banesco_status'=>'validated',
        'payment_type_label'=>$promo?'Pronto pago USD 19':'Mensualidad USD 25',
        'banesco_amount'=>$fields['amount'],'banesco_date'=>$fields['date'],
        'method'=>'Transferencia Bancaria','wisphub_task_id'=>$result['task_id']??'',
        'wisphub_status'=>$status]),'audit');
    return $status;
}

function waCredit($result) {
    crmCheck(($result['success']??false)===true,'bank');
    $rows=$result['data']['transactionDetail']??null;
    crmCheck(is_array($rows),'bank details');
    $credits=array_values(array_filter(array_is_list($rows)?$rows:[$rows],
        static fn($r)=>is_array($r) && strtoupper((string)($r['trnType']??''))==='CR'));
    crmCheck(count($credits)===1,'ambiguous credit');
    $c=$credits[0];
    return ['success'=>true,'amount'=>$c['amount']??null,'date'=>$c['trnDate']??'',
        'confirmedReference'=>$c['referenceNumber']??''];
}
