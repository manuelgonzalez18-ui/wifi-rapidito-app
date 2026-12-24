<?php
require __DIR__.'/../public/crm_payment_lib.php';
require __DIR__.'/../public/rapidito_service.php';
$day=(new DateTimeImmutable('today',new DateTimeZone('America/Caracas')))->format('Y-m-d');
foreach(['ok','zero','wrong','changed','duplicate','partial','mismatch','short','other','ambiguous','invalid','date','credit'] as $case){
    $post=0;$calls=0;$lock=false;
    $phone='584120000000';
    $data=['phone'=>'584140000000','holder'=>'Cliente Prueba','bank'=>'0102','sender'=>'584160000000','date'=>$day,
        'amount'=>$case==='short'?'123.00':($case==='invalid'?'2500,00':'2500.00'),'reference'=>'001234'];
    $row=['telefono'=>$phone,'nombre'=>'Cliénte Prueba','id_servicio'=>99,'usuario'=>'test'];
    $fetch=function($path)use($row,$case,&$calls,&$post){
        if(str_starts_with($path,'https:'))return [['fecha'=>$GLOBALS['day'],'fuente'=>'oficial','promedio'=>100]];
        if(str_starts_with($path,'clientes/?limit='))return ['count'=>$case==='ambiguous'?2:1,'results'=>$case==='ambiguous'?[$row,['id_servicio'=>12]+$row]:[$row]];
        if(str_ends_with($path,'saldo/'))return ['facturas'=>[['id'=>7,'total'=>$case==='zero'?0:25]]];
        if($path==='clientes/99/')return ['estado'=>'Activo','id_servicio'=>99];
        $calls++;
        return ['id_factura'=>7,'cliente'=>$case==='other'?['nombre'=>'Otro']+$row:$row,
          'fecha_emision'=>$GLOBALS['day'],'total'=>$case==='zero'?0:25,'total_cobrado'=>$case==='partial'?12:($case==='zero'&&!$post?0:25),'articulos'=>[['servicio'=>['id_servicio'=>99]]],
          'estado'=>$post||($calls===2&&$case==='changed')?'Pagada':'Pendiente de pago','referencia'=>$post?'001234':''];
    };
    $credit=fn($f)=>['success'=>$case!=='credit','confirmedReference'=>$case==='wrong'?'001235':'123001234','date'=>$case==='date'?'2020-01-01':$day,'amount'=>$case==='mismatch'?10:2500];
    $reserve=function()use(&$lock,$case){crmCheck($case!=='duplicate','duplicate');$lock=true;};
    $register=function($id,$ref,$date,$method,$amount,$user)use(&$post,&$lock){
        if(!$lock||$ref!=='001234'||$method!==16749||$id!=='7'||$amount!=='25.00')throw new Exception('payload');
        ++$post;return ['success'=>true];
    };
    if($case==='ok'){$crmFetch=$fetch;$crmData=$data;}
    try{$result=waRegister($data,$fetch,$credit,$reserve,$register,fn($a)=>true);}
    catch(DomainException $e){$result='review';}
    if($post!==(int)(in_array($case,['ok','zero']))||$result!==(in_array($case,['ok','zero'])?'registered':'review'))throw new Exception($case);
}
echo "CHECK 13 cases passed\n";
$credit=['trnType'=>'CR','amount'=>2500,'referenceNumber'=>'000123456','trnDate'=>$day];
if(waCredit(['success'=>true,'data'=>['transactionDetail'=>$credit]])['confirmedReference']!=='000123456')throw new Exception('bank reference');
foreach([[],[$credit,$credit],[['trnType'=>'DR']]] as $bad){
    try{waCredit(['success'=>true,'data'=>['transactionDetail'=>$bad]]);throw new Exception('expected rejection');}
    catch(DomainException $e){}
}
echo "CHECK credit guards passed\n";
$holder='María López';
foreach(['unique','missing','multiple','incomplete','overlap'] as $mode) {
    $fetch=static function($path)use($mode) {
        $first=str_ends_with($path,'offset=0');
        $n=$first ? ($mode==='multiple'?'MARIA LOPEZ':'Otro Cliente') : ($mode==='missing'?'Maria Lopez Diaz':' maria  lópez ');
        return ['count'=>2,'results'=>[['id_servicio'=>$first||$mode==='overlap'?11:12,'nombre'=>$n]],
            'next'=>$first && $mode!=='incomplete'?'more':null];
    };
    try { $got=waFind($holder,$fetch); }
    catch(DomainException $e){$got=null;}
    if($got!==($mode==='unique'?'12':null))throw new Exception($mode);
}
echo "CHECK name guards passed\n";
$case='ok';
$fields=$crmData+['chat'=>'https://wifirapidito.crminbox.io/chat/123','invoice'=>'7','service'=>'99'];
$fields['date']=$day;
foreach(['ok','invoice','service','reference','missing','duplicate','no_credit'] as $mode){
    $post=0;$lock=false;$record=null;
    $input=$fields;
    if(in_array($mode,['invoice','service','reference']))$input[$mode]='99001234';
    if($mode==='missing')unset($input['phone']);
    $creditFn=fn($f)=>['success'=>$mode!=='no_credit','confirmedReference'=>'123001234','date'=>$day,'amount'=>'2500.00'];
    $lockFn=function($id,$ref,$date,$source)use(&$lock,$mode){
        if($source!=='crminbox')throw new Exception('channel');
        crmCheck($mode!=='duplicate','duplicate');
        $lock=true;
    };
    try{$result=crmAutoRegister($input,$crmFetch,$creditFn,$lockFn,$register,function($r)use(&$record){$record=$r;return true;});}
    catch(DomainException $e){$result='review';}
    if($post!==(int)($mode==='ok')||($mode==='ok'&&($result!=='registered'||$record['source']!=='crminbox'||$record['crm_chat']!==$fields['chat'])))throw new Exception('crm '.$mode);
}
echo "CHECK CRM registration guards passed\n";

$rates=[
    ['fuente'=>'oficial','fecha'=>'2024-01-08','promedio'=>110],
    ['fuente'=>'oficial','fecha'=>'2024-01-05','promedio'=>100],
];
foreach ([
    ['2024-01-05','2475.00',true], ['2024-01-05','2525.00',true],
    ['2024-01-05','2474.99',false], ['2024-01-05','2525.01',false],
    ['2024-01-07','2500.00',true], ['2024-01-07','2750.00',false],
    ['2024-01-08','2750.00',true], ['2024-01-09','2750.00',false],
    ['2024-01-04','2500.00',false], ['2024-02-30','2750.00',false],
    ['2099-01-01','2750.00',false],
] as [$paid,$amount,$expected]) {
    try { waCheckMonthly($paid,$amount,fn($url)=>$rates); $ok=true; }
    catch(DomainException $e) { $ok=false; }
    if($ok!==$expected)throw new Exception('boundary or effective date');
}
foreach([[],array_merge($rates,$rates),[['fuente'=>'paralelo','fecha'=>'2024-01-05','promedio'=>100]]] as $bad) {
    try { waRate('2024-01-05',$bad); throw new Exception('bad rate accepted'); }
    catch(DomainException $e){}
}
foreach(['valid','different','before_invoice','already_paid','wrong_usd'] as $scenario) {
    $case='ok';$post=0;$lock=false;$record=null;
    $input=$fields;
    $input['date']='2024-01-07';
    $input['amount']='2475.00';
    $read=function($path)use($crmFetch,$rates,$scenario,&$post){
        if($path==='https://ve.dolarapi.com/v1/historicos/dolares/oficial')return $rates;
        $res=$crmFetch($path);
        if($path==='facturas/7/') {
            $res['fecha_emision']=$scenario==='before_invoice'?'2024-01-08':'2024-01-01';
            if($scenario==='already_paid')$res['estado']='Pagada';
            if($post && $scenario==='wrong_usd')$res['total_cobrado']=2475;
        }
        return $res;
    };
    $verify=fn($f)=>['success'=>true,'confirmedReference'=>'123001234','date'=>$f['date'],'amount'=>$scenario==='different'?'2475.01':'2475.00'];
    try{$state=crmAutoRegister($input,$read,$verify,$lockFn,$register,function($r)use(&$record){$record=$r;return true;});}
    catch(DomainException $e){$state='review';}
    $want=match($scenario){'valid'=>'registered','wrong_usd'=>'submitted',default=>'review'};
    if($state!==$want || $post!==(int)($want!=='review') || ($post && $record['banesco_amount']!=='2475.00'))throw new Exception($scenario);
}
echo "CHECK historical rates, tolerance, currency and exact bank reconciliation passed\n";

foreach(['floor','above','short','normal','wrong_bank_amount','duplicate','bad_flag','paid','future','zero_invoice','standard_invoice'] as $mode) {
    $post=0;$lock=false;$record=null;
    $input=$fields;
    $input['early_payment']=match($mode){'normal'=>false,'bad_flag'=>'yes',default=>true};
    $input['date']=$mode==='future'?'2099-12-31':'2024-01-07';
    $input['amount']=match($mode){'short'=>'16999.99','above'=>'18100.99',default=>'17000.00'};
    $read=function($path)use($crmFetch,$rates,$mode,&$post){
        if(str_starts_with($path,'https:'))return $rates;
        $res=$crmFetch($path);
        $total=match($mode){'zero_invoice'=>0,'standard_invoice'=>25,default=>19};
        if(str_ends_with($path,'saldo/'))$res['facturas'][0]['total']=$total;
        if($path==='facturas/7/'){
            $res['fecha_emision']='2024-01-01';
            $res['total']=$total;
            $res['total_cobrado']=$post?19:0;
            if($mode==='paid')$res['estado']='Pagada';
        }
        return $res;
    };
    $verify=fn($f)=>['success'=>true,'confirmedReference'=>'123001234','date'=>$f['date'],'amount'=>$mode==='wrong_bank_amount'?'17000.01':$f['amount']];
    $pay=function($id,$ref,$date,$method,$usd)use(&$post,&$lock){
        if(!$lock||$usd!=='19.00'||$method!==16749)throw new Exception('promotion payload');
        $post++;return ['success'=>true];
    };
    $reservePromo=function()use(&$lock,$mode){crmCheck($mode!=='duplicate','duplicate');$lock=true;};
    try{$state=crmAutoRegister($input,$read,$verify,$reservePromo,$pay,function($r)use(&$record){$record=$r;return true;});}
    catch(DomainException $e){$state='review';}
    $ok=in_array($mode,['floor','above','zero_invoice','standard_invoice']);
    if($post!==(int)$ok || $state!==($ok?'registered':'review') || ($ok && $record['banesco_amount']!==$input['amount']))throw new Exception('promotion '.$mode);
}
echo "CHECK promotion threshold, duplicate and bank controls passed\n";
