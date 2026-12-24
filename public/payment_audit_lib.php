<?php
function paymentAuditPrivateDir() {
    $dir = dirname(__DIR__) . '/.wifi-rapidito-private';
    if (!is_dir($dir)) @mkdir($dir, 0700, true);
    return $dir;
}

function rapiditoCrmEnabled() {
    $flag = getenv('RAPIDITO_CRM_ENABLED');
    if ($flag === false) {
        if (!in_array($_SERVER['HTTP_HOST'] ?? '', ['wifirapidito.com', 'www.wifirapidito.com'], true)
            || empty($_SERVER['HTTPS']) || $_SERVER['HTTPS'] === 'off') return false;
    } elseif ($flag !== '1') return false;
    foreach (['crm_staff.php','crm_payment_lib.php','crm_inbox.php'] as $module) {
        if (!is_readable(__DIR__ . '/' . $module)) return false;
    }
    $dir = paymentAuditPrivateDir();
    return is_dir($dir) && is_writable($dir) && !is_link($dir);
}

function paymentAuditStorePath() {
    return paymentAuditPrivateDir() . '/payment-audit.jsonl';
}

function normalizePaymentAuditRecord($record) {
    $now = gmdate('c');
    return [
        'id' => $record['id'] ?? bin2hex(random_bytes(8)),
        'created_at' => $record['created_at'] ?? $now,
        'source' => in_array(($record['source'] ?? ''), ['portal', 'whatsapp_bot', 'crminbox'], true) ? $record['source'] : 'unknown',
        'crm_chat' => trim((string)($record['crm_chat'] ?? '')),
        'client_name' => trim((string)($record['client_name'] ?? '')),
        'username' => trim((string)($record['username'] ?? '')),
        'client_id' => trim((string)($record['client_id'] ?? '')),
        'client_document' => trim((string)($record['client_document'] ?? '')),
        'client_phone' => trim((string)($record['client_phone'] ?? '')),
        'client_email' => trim((string)($record['client_email'] ?? '')),
        'service_id' => trim((string)($record['service_id'] ?? '')),
        'invoice_id' => trim((string)($record['invoice_id'] ?? '')),
        'payment_id' => trim((string)($record['payment_id'] ?? '')),
        'reference' => trim((string)($record['reference'] ?? '')),
        'amount' => is_numeric($record['amount'] ?? null) ? (float)$record['amount'] : null,
        'currency' => trim((string)($record['currency'] ?? 'VES')),
        'payment_date' => trim((string)($record['payment_date'] ?? '')),
        'payment_time' => trim((string)($record['payment_time'] ?? '')),
        'payment_type' => trim((string)($record['payment_type'] ?? '')),
        'payment_type_label' => trim((string)($record['payment_type_label'] ?? '')),
        'method' => trim((string)($record['method'] ?? 'Transferencia Banesco')),
        'bank_id' => trim((string)($record['bank_id'] ?? '')),
        'bank_name' => trim((string)($record['bank_name'] ?? '')),
        'payer_phone' => trim((string)($record['payer_phone'] ?? '')),
        'banesco_status' => trim((string)($record['banesco_status'] ?? 'validated')),
        'banesco_reference' => trim((string)($record['banesco_reference'] ?? '')),
        'banesco_amount' => is_numeric($record['banesco_amount'] ?? null) ? (float)$record['banesco_amount'] : null,
        'banesco_date' => trim((string)($record['banesco_date'] ?? '')),
        'banesco_concept' => trim((string)($record['banesco_concept'] ?? '')),
        'wisphub_status' => trim((string)($record['wisphub_status'] ?? 'registered')),
        'wisphub_task_id' => trim((string)($record['wisphub_task_id'] ?? '')),
    ];
}

function appendPaymentAudit($record) {
    $row = normalizePaymentAuditRecord($record);
    $path = paymentAuditStorePath();
    $fp = @fopen($path, 'c+');
    if (!$fp) return false;
    if (!flock($fp, LOCK_EX)) { fclose($fp); return false; }

    rewind($fp);
    $existing = stream_get_contents($fp);
    $dedupeKey = strtolower($row['source'] . '|' . $row['invoice_id'] . '|' . $row['reference']);
    if ($existing) {
        $lines = preg_split('/\r?\n/', trim($existing));
        foreach (array_slice($lines, -800) as $line) {
            $item = json_decode($line, true);
            if (!is_array($item)) continue;
            $key = strtolower(($item['source'] ?? '') . '|' . ($item['invoice_id'] ?? '') . '|' . ($item['reference'] ?? ''));
            if ($key === $dedupeKey) {
                flock($fp, LOCK_UN);
                fclose($fp);
                return true;
            }
        }
    }

    fseek($fp, 0, SEEK_END);
    $ok = fwrite($fp, json_encode($row, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES) . "\n") !== false;
    fflush($fp);
    flock($fp, LOCK_UN);
    fclose($fp);
    @chmod($path, 0600);
    return $ok;
}

// Shared by the portal, the assistant using this proxy and finance staff.
// A lost HTTP response must never trigger another credit automatically.
function reserveVerifiedTransfer($invoice, $reference, $date, $channel) {
    $invoice = ltrim((string)$invoice, '0');
    $suffix = substr(trim((string)$reference), -6);
    $day = substr($date, 0, 10);
    if (!$invoice || !$suffix || !$day) throw new RuntimeException('Faltan datos de conciliación.');
    $file = paymentAuditPrivateDir() . '/transfer-claims.jsonl';
    $lock = @fopen($file, 'a+');
    if (!$lock || !flock($lock, LOCK_EX)) throw new RuntimeException('No se pudo bloquear el registro.');
    try {
        $matches = static function ($row) use ($invoice, $suffix, $day) {
            if (!is_array($row)) throw new RuntimeException('Historial ilegible. Revisar antes de registrar.');
            return ltrim((string)($row['invoice_id'] ?? ''), '0') === $invoice ||
                (substr($row['payment_date'] ?? '', 0, 10) === $day &&
                 substr(trim((string)(($row['banesco_reference'] ?? '') ?: ($row['reference'] ?? ''))), -6) === $suffix);
        };
        $audit = paymentAuditStorePath();
        $history = null;
        if (file_exists($audit)) {
            $history = @fopen($audit, 'r');
            if (!$history || !flock($history, LOCK_SH)) throw new RuntimeException('Historial no disponible.');
        }
        foreach ([$lock, $history] as $stream) {
            if (!$stream) continue;
            rewind($stream);
            while (($line = fgets($stream)) !== false) {
                if (trim($line) !== '' && $matches(json_decode($line, true))) {
                    throw new DomainException('Factura o referencia ya procesada o en revisión. Comprueba WispHub.');
                }
            }
            if (!feof($stream)) throw new RuntimeException('Historial incompleto.');
        }
        $record = json_encode(['invoice_id'=>$invoice, 'reference'=>$suffix, 'payment_date'=>$day,
            'source'=>$channel, 'created_at'=>gmdate('c')], JSON_THROW_ON_ERROR) . "\n";
        if (fwrite($lock, $record) !== strlen($record) || !fflush($lock)) {
            throw new RuntimeException('No se pudo reservar el registro.');
        }
    } finally {
        if (is_resource($history ?? null)) fclose($history);
        fclose($lock);
    }
}
