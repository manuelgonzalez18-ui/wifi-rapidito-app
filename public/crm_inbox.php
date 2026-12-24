<?php
// Server-to-server intake only. This endpoint cannot validate or apply payments.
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
    echo json_encode(['queued'=>$added]);
} catch (DomainException $e) {
    http_response_code(422);
    echo json_encode(['error'=>$e->getMessage()]);
} catch (Throwable $e) {
    http_response_code(503);
}
