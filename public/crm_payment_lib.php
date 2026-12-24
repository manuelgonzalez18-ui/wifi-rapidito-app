<?php
// No HTTP handlers in this module. Values received from CRM Inbox are untrusted.
function crmCheck($ok, $message) {
    if (!$ok) throw new DomainException($message);
}

function crmFields(array $input, $partial = false) {
    $patterns = [
        'chat' => '~^https://wifirapidito\.crminbox\.io/chat/[0-9]{1,18}$~D',
        'holder' => '/^[^\x00-\x1f]{2,120}$/uD',
        'invoice' => '/^[0-9]{1,15}$/D',
        'service' => '/^[0-9]{1,15}$/D',
        'date' => '/^\d{4}-\d{2}-\d{2}$/D',
        'bank' => '/^0[0-9]{3}$/D',
        'phone' => '/^(?:0|58)4[0-9]{9}$/D',
        'reference' => '/^[0-9]{6,24}$/D',
        'amount' => '/^[0-9]{1,10}(?:[.,][0-9]{1,2})?$/D',
    ];
    $out = [];
    foreach ($patterns as $key => $pattern) {
        if ($partial && $key !== 'chat' && !isset($input[$key])) continue;
        $value = $input[$key] ?? '';
        crmCheck(is_string($value) && preg_match($pattern, trim($value)), "Revisa el campo $key.");
        $out[$key] = trim($value);
    }
    foreach (['invoice','service'] as $key) {
        if (isset($out[$key])) {
            $out[$key] = ltrim($out[$key], '0');
            crmCheck($out[$key] !== '', 'Identificador inválido.');
        }
    }
    if (isset($out['date'])) {
        $zone = new DateTimeZone('America/Caracas');
        $date = DateTimeImmutable::createFromFormat('!Y-m-d', $out['date'], $zone);
        crmCheck($date && $date->format('Y-m-d') === $out['date'] && $date <= new DateTimeImmutable('today', $zone), 'Fecha inválida o futura.');
    }
    if (isset($out['amount'])) {
        $out['amount'] = number_format((float)str_replace(',', '.', $out['amount']), 2, '.', '');
        crmCheck((float)$out['amount'] > 0, 'El monto debe ser positivo.');
    }
    if (isset($out['phone'])) $out['phone'] = '58' . substr($out['phone'], -10);
    if (array_key_exists('early_payment',$input)) {
        crmCheck(is_bool($input['early_payment']),'Indicador de pronto pago inválido.');
        $out['early_payment']=$input['early_payment'];
    }
    return $out;
}

function crmVerifyCredit($fields, $result) {
    crmCheck(($result['success'] ?? false) === true, 'Banesco no confirmó este abono.');
    $ref = (string)($result['confirmedReference'] ?? '');
    $date = substr((string)($result['date'] ?? ''), 0, 10);
    crmCheck(preg_match('/^[0-9]{6,32}$/D', $ref)
        && str_ends_with($ref, $fields['reference'])
        && $date === $fields['date']
        && is_numeric($result['amount'] ?? null)
        && number_format((float)$result['amount'], 2, '.', '') === $fields['amount'],
        'Referencia, fecha o monto bancario ausente o diferente. Revisión manual.');
    return $ref;
}

function crmPending($invoice, array $rows) {
    foreach ($rows as $row) {
        if (ltrim((string)($row['id_factura'] ?? $row['id'] ?? ''), '0') === $invoice) return true;
    }
    return false;
}

function crmInvoice($fields, $raw, $normalized) {
    $state = $raw['estado'] ?? '';
    if (is_array($state)) $state = $state['nombre'] ?? $state['id'] ?? '';
    crmCheck(in_array(strtolower(trim((string)$state)), ['1','pendiente de pago','pendiente'], true)
        && empty($normalized['payment_id']) && empty($raw['pagos'])
        && (float)($raw['total_cobrado'] ?? 0) == 0,
        'La factura no está pendiente o ya tiene un abono.');
    crmCheck(ltrim($normalized['invoice_id'], '0') === $fields['invoice']
        && $normalized['service_id'] === $fields['service']
        && strcasecmp(trim($normalized['client_name']), $fields['holder']) === 0,
        'Comprueba titular, factura e ID de servicio en WispHub.');
    $due = $raw['total'] ?? $raw['total_factura'] ?? null;
    crmCheck(is_numeric($due) && (float)$due > 0, 'Total cero o desconocido. Requiere conciliación manual.');
    return ['name' => $normalized['client_name'], 'total' => (string)$due,
        'client' => $normalized['client_id'], 'username' => $normalized['username']];
}

function crmTicket($saved, $token, $now) {
    crmCheck(is_array($saved) && is_string($token) && hash_equals($saved['token'], $token)
        && $saved['expires'] > $now, 'Validación vencida o usada. Vuelve a consultar.');
    return $saved;
}

// Use a directory outside the public web root. Only retain structured fields.
function crmQueueDir() {
    $dir = paymentAuditPrivateDir() . '/crm';
    if (!is_dir($dir)) @mkdir($dir, 0700, true);
    if (!is_dir($dir) || !is_writable($dir)) throw new RuntimeException('Queue unavailable');
    return $dir;
}

function crmReceive(array $body) {
    $event = $body['event'] ?? '';
    crmCheck(is_string($event) && preg_match('/^[a-zA-Z0-9_.:-]{1,128}$/D', $event), 'Evento inválido.');
    $key = hash('sha256', $event);
    $row = crmFields($body, true) + ['event'=>$key];
    $path = crmQueueDir() . '/' . $key . '.json';
    $fp = @fopen($path, 'x');
    if (!$fp) {
        if (is_file($path) && filesize($path) > 0) return false;
        throw new RuntimeException('Queue unavailable');
    }
    try {
        $json = json_encode($row, JSON_THROW_ON_ERROR);
        if (!flock($fp, LOCK_EX) || fwrite($fp, $json) !== strlen($json) || !fflush($fp)) {
            unlink($path);
            throw new RuntimeException('Queue write failed');
        }
    } finally { fclose($fp); }
    return true;
}

function crmInbox() {
    $items = [];
    foreach (glob(crmQueueDir() . '/*.json') ?: [] as $path) {
        if (filemtime($path) < time()-30*86400) { unlink($path); continue; }
        $row = json_decode(file_get_contents($path), true);
        if (isset($row['chat'])) $items[] = $row;
    }
    return $items;
}

function crmDismiss($chat, $event) {
    if (!is_string($event) || !preg_match('/^[a-f0-9]{64}$/D', $event)) return;
    $path = crmQueueDir() . '/' . $event . '.json';
    $row = json_decode((string)@file_get_contents($path), true);
    if (($row['chat'] ?? '') === $chat) file_put_contents($path, '{}', LOCK_EX);
}

// Reuse the same bank and invoice checks as the signed WhatsApp handler.
function crmAutoRegister($body,$fetch,$credit,$reserve,$register,$audit) {
    $fields=crmFields($body,true);
    if(array_diff(['holder','phone','date','amount','bank','reference'],array_keys($fields)))return 'incomplete';
    $full=$fields['reference'];
    $fields['reference']=substr($full,-6);
    $sender=$body['sender']??'';
    crmCheck(is_string($sender) && preg_match('/^(?:0|58)4[0-9]{9}$/D',$sender),'sender');
    $fields['sender']='58'.substr($sender,-10);
    $read=static function($path)use($fields,$fetch){
        if(preg_match('~^clientes/(\d+)/saldo/$~',$path,$m) && isset($fields['service']))
            crmCheck($m[1]===$fields['service'],'service');
        if(preg_match('~^facturas/(\d+)/$~',$path,$m) && isset($fields['invoice']))
            crmCheck($m[1]===$fields['invoice'],'invoice');
        return $fetch($path);
    };
    $check=static function($f)use($credit,$full){
        $result=$credit($f);
        crmCheck(str_ends_with((string)($result['confirmedReference']??''),$full),'reference');
        return $result;
    };
    $lock=static function($invoice,$ref,$date)use($reserve){
        $reserve($invoice,$ref,$date,'crminbox');
    };
    $log=static function($record)use($audit,$fields){
        $record['source']='crminbox';
        $record['crm_chat']=$fields['chat'];
        return $audit($record);
    };
    return waRegister($fields,$read,$check,$lock,$register,$log);
}
