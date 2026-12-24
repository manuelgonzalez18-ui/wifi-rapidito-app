<?php
// Private library. All balances and account identifiers are sourced from WispHub.
function waPhone($raw) {
    $digits=preg_replace('/[^0-9]/','',(string)$raw);
    return preg_match('/^(?:0|58)?4[0-9]{9}$/D',$digits) ? '58'.substr($digits,-10) : '';
}
function waName($raw) {
    return mb_strtolower(trim(preg_replace('/\s+/u',' ',(string)$raw)),'UTF-8');
}
function waFind($sender,$holder,$fetch) {
    $found=[];
    foreach (['0','58',''] as $prefix) {
        $list=$fetch('clientes/?telefono='.$prefix.substr($sender,-10).'&limit=100');
        crmCheck(isset($list['results']) && empty($list['next']) && count($list['results'])<100,'directory');
        foreach ($list['results'] as $row) {
            if (waPhone($row['telefono']??'')!==$sender || waName($row['nombre']??'')!==waName($holder)) continue;
            $id=(string)$row['id_servicio'];
            crmCheck(preg_match('/^[1-9][0-9]{0,14}$/D',$id),'service');
            $found[$id]=true;
        }
    }
    crmCheck(count($found)===1,'ambiguous');
    return (string)array_key_first($found);
}
function waDue($id,$sender,$holder,$fetch) {
    $rows=$fetch("clientes/$id/saldo/")['facturas']??[];
    crmCheck(count($rows)===1 && is_numeric($rows[0]['total']) && (float)$rows[0]['total']===25.0,'balance');
    $invoice=(string)$rows[0]['id'];
    crmCheck(preg_match('/^[1-9][0-9]{0,14}$/D',$invoice),'invoice');
    $f=$fetch("facturas/$invoice/");
    $c=$f['cliente'];
    crmCheck((string)$f['id_factura']===$invoice && count($f['articulos'])===1
        && (string)$f['articulos'][0]['servicio']['id_servicio']===$id
        && waName($holder)===waName($c['nombre']) && waPhone($c['telefono'])===$sender
        && !empty($c['usuario']) && empty($f['referencia']) && empty($f['pagos']) && empty($f['id_pago'])
        && is_numeric($f['total']) && (float)$f['total']===25.0
        && empty($f['forma_pago']) && is_numeric($f['total_cobrado']??0)
        && in_array((float)($f['total_cobrado']??0),[0.0,25.0],true)
        && in_array(strtolower(trim((string)$f['estado'])),['pendiente de pago','pendiente','1'],true),'invoice mismatch');
    return [$invoice,$c['usuario'],$c['nombre']];
}
function waRegister($data,$fetch,$credit,$reserve,$register,$audit) {
    $sender=$data['sender'];
    crmCheck(preg_match('/^584[0-9]{9}$/D',$sender) && preg_match('/^[0-9]{6}$/D',$data['reference'])
        && preg_match('/^[0-9]{1,10}\.[0-9]{2}$/D',$data['amount']),'format');
    $fields=array_intersect_key($data,array_flip(['holder','phone','date','amount','reference','bank']));
    crmCheck(count($fields)===6 && preg_match('/^584[0-9]{9}$/D',$fields['phone'])
        && preg_match('/^0[0-9]{3}$/D',$fields['bank']) && strlen($fields['holder'])<=120
        && trim($fields['holder'])!=='','invalid');
    $tz=new DateTimeZone('America/Caracas');
    $today=new DateTimeImmutable('today',$tz);
    $rate=$fetch('https://ve.dolarapi.com/v1/dolares/oficial');
    $published=new DateTimeImmutable($rate['fechaActualizacion']);
    $price=$rate['promedio']??null;
    crmCheck(!empty($rate['fechaActualizacion']) && is_numeric($price) && $price>0
        && $published->getTimestamp()<=time()+300 && $published->getTimestamp()>=time()-96*3600
        && $fields['date']===$today->format('Y-m-d')
        && number_format(25*$price,2,'.','')===$fields['amount'],'rate or amount');
    $sid=waFind($sender,$fields['holder'],$fetch);
    $before=waDue($sid,$sender,$fields['holder'],$fetch);
    [$invoice,$user,$name]=$before;
    $ref=crmVerifyCredit($fields,$credit($fields));
    crmCheck(waDue($sid,$sender,$fields['holder'],$fetch)===$before,'changed');
    $reserve($invoice,$ref,$fields['date'],'whatsapp_bot');
    $result=$register($invoice,$fields['reference'],$fields['date'],16749,$fields['amount'],$user);
    crmCheck(($result['success']??false)===true,'unconfirmed');
    $status='submitted';
    for($i=0;$i<3;$i++) {
        try {
            $f=$fetch("facturas/$invoice/");
            $service=$fetch("clientes/$sid/");
            if(strtolower((string)$f['estado'])==='pagada' && strtolower((string)$service['estado'])==='activo'
               && (string)$service['id_servicio']===$sid && (string)$f['id_factura']===$invoice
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
