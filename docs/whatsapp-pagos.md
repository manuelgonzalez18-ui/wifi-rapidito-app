# Cobros por WhatsApp

El número de cobros usa rapidito_cobros.py y rapidito_reply.py. La otra línea sigue su flujo normal. El bot solicita seis datos tras reconocer una imagen o PDF. La respuesta puede ser un mensaje de seis líneas en orden o campos rotulados con dos puntos. También se admite el nombre del banco, la palabra «hoy» o el día y el mes escritos en español. Si no se incluye el año, la fecha debe corresponder al día del mensaje en Venezuela. Se puede poner «Referencia» en una línea y el número en la siguiente. El importe sigue requiriendo punto y dos decimales. Ejemplo ficticio

    Cliente Prueba
    24/12/2026
    0102
    04120000000
    1234.50
    001234

Las referencias conservan los seis últimos dígitos. El importe requiere punto y dos decimales. Solo se procesa una respuesta completa por remitente durante las 24 horas posteriores a la reserva del comprobante. Las respuestas incompletas con rótulos se acumulan en SQLite. El chat en CRM Inbox queda disponible para revisión.

El portal verifica la firma HMAC, la antigüedad y el identificador único de la solicitud. Se busca el nombre completo del titular en todas las páginas de WispHub, aunque el número de WhatsApp sea distinto. Se ignoran espacios repetidos, mayúsculas y tildes. Se conserva la distinción entre n y ñ. El nombre debe identificar un solo servicio y coincidir con el de la factura. El teléfono del Pago Móvil se usa en la consulta bancaria. Se requiere una sola factura pendiente por USD 25 o con total cero, sin evidencia de un pago previo. La fecha del abono debe estar entre la emisión de la factura y hoy en Caracas. La tasa oficial se consulta en el histórico de DolarAPI por fecha efectiva. En días sin publicación se conserva la tasa anterior solo entre dos publicaciones separadas por un máximo de siete días. Si falta una tasa fiable, el caso pasa a revisión.

Se aceptan montos entre 24,75 y 25,25 dólares multiplicados por la tasa, redondeando cada límite al céntimo. Banesco debe confirmar el importe exacto en bolívares. El registro conserva ese importe y la fecha bancaria en la auditoría. WispHub recibe USD 25, incluso con total cero, lo que puede generar saldo a favor. Las facturas ya pagadas no se reabren automáticamente. El banco debe confirmar un único crédito con la misma fecha, importe y referencia. La reserva por factura o fecha y referencia se comparte con el portal. El método 16749 y la acción 1 solicitan registrar y activar.

## Operación

- registered indica que se observó la factura pagada con la referencia y el servicio activo.
- submitted significa que WispHub aceptó la solicitud, pero falta confirmar el resultado final.
- review o reserved requieren conciliación humana. Revisar la conversación, el crédito bancario, la factura y el servicio. No reintentar a ciegas ni borrar reservas.
- Las etapas se anotan sin datos del cliente en wa-stages.log, en el directorio privado. La ruta pública rapidito_whatsapp.php usa los módulos del portal. Fuera de la raíz web, .wifi-rapidito-private contiene wa-service.php (rapidito_service.php) y wa-key. La clave correspondiente del contenedor está en /var/lib/rapidito-cobros/portal-key. No incluir secretos en Git.
- Conservar ese directorio y claims.db al sustituir el contenedor. Verificar el montaje y empaquetar ambos módulos Python junto al adaptador ASGI antes de recrearlo. No reemplazar el bot activo por una versión incompatible.


## Promoción de pronto pago

El cliente indica «Pagué en promoción» en el pie de la foto o PDF, después del comprobante o como línea adicional en el mensaje de datos. La declaración corresponde al comprobante actual y debe llegar antes de cerrar la validación. El adaptador autenticado de CRM Inbox puede transmitir el booleano early_payment cuando exista esa declaración explícita. El importe o el texto extraído de la imagen por sí solos no indican una promoción.

El mínimo inclusivo es Bs 17.000,00. Banesco debe confirmar el abono exacto. Se registran USD 19 por transferencia y se solicita activar el servicio en una única factura pendiente de 19, 25 o cero. WispHub puede ajustar el saldo del cliente por la diferencia. Los casos anteriores a la emisión, ambiguos, con pagos previos o fuera de estas condiciones pasan a revisión. No se aplica la tolerancia de la mensualidad ordinaria a esta promoción.
