# Cobros por WhatsApp

El número de cobros usa rapidito_cobros.py y rapidito_reply.py. La otra línea sigue su flujo normal. El bot solicita seis datos tras reconocer una imagen o PDF. La respuesta puede ser un mensaje de seis líneas en orden o campos rotulados con dos puntos. También se admite el nombre del banco, la palabra «hoy» o el día y el mes escritos en español. Si no se incluye el año, la fecha debe corresponder al día del mensaje en Venezuela. Se puede poner «Referencia» en una línea y el número en la siguiente. El importe sigue requiriendo punto y dos decimales. Ejemplo ficticio

    Cliente Prueba
    24/12/2026
    0102
    04120000000
    1234.50
    001234

Las referencias conservan los seis últimos dígitos. El importe requiere punto y dos decimales. Solo se procesa una respuesta completa por remitente durante las 24 horas posteriores a la reserva del comprobante. Las respuestas incompletas con rótulos se acumulan en SQLite. El chat en CRM Inbox queda disponible para revisión.

El portal verifica la firma HMAC, la antigüedad y el identificador único de la solicitud. Se busca el nombre completo del titular en todas las páginas de WispHub, aunque el número de WhatsApp sea distinto. Se ignoran espacios repetidos, mayúsculas y tildes. Se conserva la distinción entre n y ñ. El nombre debe identificar un solo servicio y coincidir con el de la factura. El teléfono del Pago Móvil se usa en la consulta bancaria. Se requiere una sola mensualidad de USD 25 pendiente, sin referencia ni método de pago, pagada hoy según Caracas por el equivalente exacto a la tasa que usa el portal. No se permiten pagos parciales, saldos cero ni conversiones históricas. El banco debe confirmar un único crédito con la misma fecha, importe y referencia. La reserva por factura o fecha y referencia se comparte con el portal. El método 16749 y la acción 1 solicitan registrar y activar.

## Operación

- registered indica que se observó la factura pagada con la referencia y el servicio activo.
- submitted significa que WispHub aceptó la solicitud, pero falta confirmar el resultado final.
- review o reserved requieren conciliación humana. Revisar la conversación, el crédito bancario, la factura y el servicio. No reintentar a ciegas ni borrar reservas.
- Las etapas se anotan sin datos del cliente en wa-stages.log, en el directorio privado. La ruta pública rapidito_whatsapp.php usa los módulos del portal. Fuera de la raíz web, .wifi-rapidito-private contiene wa-service.php (rapidito_service.php) y wa-key. La clave correspondiente del contenedor está en /var/lib/rapidito-cobros/portal-key. No incluir secretos en Git.
- Conservar ese directorio y claims.db al sustituir el contenedor. Verificar el montaje y empaquetar ambos módulos Python junto al adaptador ASGI antes de recrearlo. No reemplazar el bot activo por una versión incompatible.

