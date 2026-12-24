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
        if(str_starts_with($path,'https:'))return ['fechaActualizacion'=>gmdate('c'),'promedio'=>100];
        if(str_starts_with($path,'clientes/?limit='))return ['count'=>$case==='ambiguous'?2:1,'results'=>$case==='ambiguous'?[$row,['id_servicio'=>12]+$row]:[$row]];
        if(str_ends_with($path,'saldo/'))return ['facturas'=>[['id'=>7,'total'=>$case==='zero'?0:25]]];
        if($path==='clientes/99/')return ['estado'=>'Activo','id_servicio'=>99];
        $calls++;
        return ['id_factura'=>7,'cliente'=>$case==='other'?['nombre'=>'Otro']+$row:$row,
          'total'=>25,'total_cobrado'=>$case==='partial'?12:25,'articulos'=>[['servicio'=>['id_servicio'=>99]]],
          'estado'=>$post||($calls===2&&$case==='changed')?'Pagada':'Pendiente de pago','referencia'=>$post?'001234':''];
    };
    $credit=fn($f)=>['success'=>$case!=='credit','confirmedReference'=>$case==='wrong'?'001235':'123001234','date'=>$case==='date'?'2020-01-01':$day,'amount'=>$case==='mismatch'?10:2500];
    $reserve=function()use(&$lock,$case){crmCheck($case!=='duplicate','duplicate');$lock=true;};
    $register=function($id,$ref,$date,$method,$amount,$user)use(&$post,&$lock){
        if(!$lock||$ref!=='001234'||$method!==16749||$id!=='7'||$amount!=='2500.00')throw new Exception('payload');
        ++$post;return ['success'=>true];
    };
    if($case==='ok'){$crmFetch=$fetch;$crmData=$data;}
    try{$result=waRegister($data,$fetch,$credit,$reserve,$register,fn($a)=>true);}
    catch(DomainException $e){$result='review';}
    if($post!==(int)($case==='ok')||$result!==($case==='ok'?'registered':'review'))throw new Exception($case);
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
