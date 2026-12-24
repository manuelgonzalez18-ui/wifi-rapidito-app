<?php
// Included only after validated_payments.php checks the staff session and finance permission.
if (!defined('RAPIDITO_STAFF_CRM')) { http_response_code(404); exit; }
require_once __DIR__ . '/crm_payment_lib.php';

function crmCurrentInvoice($fields) {
    $url = rtrim(WISPHUB_API_URL, '/') . '/facturas/' . $fields['invoice'] . '/';
    $result = vpFetchJson($url);
    crmCheck($result['ok'], 'No se pudo consultar la factura en WispHub.');
    $invoice = crmInvoice($fields, $result['data'], vpNormalizeInvoice($result['data']));
    $saldo = vpFetchJson(rtrim(WISPHUB_API_URL, '/') . '/clientes/' . $fields['service'] . '/saldo/');
    $rows = $saldo['data']['facturas'] ?? null;
    crmCheck($saldo['ok'] && is_array($rows), 'Saldo del servicio no disponible.');
    crmCheck(crmPending($fields['invoice'], $rows), 'La factura no aparece pendiente para este servicio.');
    return $invoice;
}

function crmBank($fields) {
    require_once __DIR__ . '/banesco_api.php';
    crmCheck(BANESCO_ENV === 'PROD', 'El banco no está en producción. Registro bloqueado.');
    return crmVerifyCredit($fields, BanescoAPI::checkTransaction(substr($fields['reference'], -6), [
        'paymentDate' => $fields['date'], 'amount' => (float)$fields['amount'],
        'bankId' => $fields['bank'], 'phoneNum' => $fields['phone'],
    ]));
}

if (!function_exists('rapiditoCrmEnabled') || !rapiditoCrmEnabled()) vpRespond(404, ['error'=>'Integración CRM desactivada.']);
if (!$secure || ($_SERVER['HTTP_ORIGIN'] ?? '') !== 'https://' . $_SERVER['HTTP_HOST']
    || ($_SERVER['HTTP_X_RAPIDITO_CRM'] ?? '') !== '1'
    || !str_starts_with($_SERVER['CONTENT_TYPE'] ?? '', 'application/json')) {
    vpRespond(403, ['error'=>'Usa el portal web seguro de la empresa.']);
}

$reserved = false;
try {
    $request = json_decode(file_get_contents('php://input', false, null, 0, 8193), true);
    crmCheck(is_array($request), 'Solicitud inválida.');
    $action = $request['action'] ?? '';
    if ($action === 'inbox') vpRespond(200, ['items'=>crmInbox()]);
    if ($action === 'validate') {
        unset($_SESSION['crm_ticket']);
        $fields = crmFields($request);
        $invoice = crmCurrentInvoice($fields);
        $ref = crmBank($fields);
        $event = is_string($request['event'] ?? null) ? $request['event'] : '';
        $token = bin2hex(random_bytes(24));
        $_SESSION['crm_ticket'] = compact('fields','invoice','ref','token','event') + ['expires'=>time()+300];
        vpRespond(200, ['token'=>$token,'name'=>$invoice['name'],'total'=>$invoice['total'],
            'reference'=>substr($ref,-6),'amount'=>$fields['amount'],'date'=>$fields['date']]);
    }
    crmCheck($action === 'register', 'Acción desconocida.');
    $saved = crmTicket($_SESSION['crm_ticket'] ?? null, $request['token'] ?? null, time());
    unset($_SESSION['crm_ticket']);
    session_write_close();
    $fields = $saved['fields'];
    $ref = $saved['ref'];
    crmCheck(crmCurrentInvoice($fields) === $saved['invoice'], 'Cambió la factura. Revisa de nuevo.');
    require_once __DIR__ . '/proxy_payments.php';
    reserveVerifiedTransfer($fields['invoice'], $ref, $fields['date'], 'crminbox');
    $reserved = true;
    $result = registrarPagoAutorizado($fields['invoice'], substr($ref,-6), $fields['date'],
        16749, $fields['amount'], $saved['invoice']['username']);
    $recorded = appendPaymentAudit([
        'source'=>'crminbox', 'crm_chat'=>$fields['chat'], 'invoice_id'=>$fields['invoice'],
        'service_id'=>$fields['service'], 'client_id'=>$saved['invoice']['client'],
        'client_name'=>$fields['holder'], 'username'=>$saved['invoice']['username'],
        'amount'=>$fields['amount'], 'currency'=>'VES', 'payment_date'=>$fields['date'],
        'reference'=>substr($ref,-6), 'bank_id'=>$fields['bank'], 'payer_phone'=>$fields['phone'],
        'method'=>'Transferencia Bancaria', 'banesco_reference'=>$ref, 'banesco_amount'=>$fields['amount'],
        'banesco_date'=>$fields['date'], 'banesco_status'=>'validated',
        'wisphub_status'=>'submitted', 'wisphub_task_id'=>$result['task_id'] ?? '',
    ]);
    if (!$recorded) throw new RuntimeException('audit');
    crmDismiss($fields['chat'], $saved['event']);
    vpRespond(200, ['message'=>'Solicitud enviada a WispHub. Comprueba el pago y la activación en el servicio antes de notificar al cliente.']);
} catch (DomainException $e) {
    vpRespond(409, ['error'=>$e->getMessage()]);
} catch (Throwable $e) {
    vpRespond(503, ['error'=>$reserved ? 'Resultado incierto. No repitas el registro. Concilia en WispHub.' : 'Consulta no disponible. No se confirmó el registro.']);
}
