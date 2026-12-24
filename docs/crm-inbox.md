# Pagos móviles desde CRM Inbox

El módulo se habilita en los dos dominios HTTPS de producción cuando están presentes los archivos CRM y el directorio de auditoría permite escritura. El receptor de eventos requiere además una clave privada. El personal de finanzas revisa los datos en **Finanzas → Pagos validados → CRM Inbox**. Puede copiar los campos del chat o elegir un evento de la bandeja. El enlace abre el comprobante original en CRM Inbox. No se descargan archivos ni se envían mensajes a los clientes. No hay OCR.

## Instalación

1. Publicar juntos el frontend y los PHP del cambio sobre el mismo origen HTTPS que usa la sesión de personal. El despliegue parcial de payment-stack-repair por sí solo no incluye los archivos CRM. Verificar PHP 8.1+, cURL, sesiones y el permiso de finanzas o de administrador. No habilitar el módulo en un servidor con versiones parciales.
2. Verificar que el directorio de auditoría .wifi-rapidito-private esté fuera de la raíz pública, sea persistente y tenga permisos exclusivos del servidor. Todos los procesos de registro deben compartir ese directorio y respetar flock. Usar un solo servidor si no se garantiza el bloqueo compartido. Mantener la configuración existente de WispHub y Banesco en el servidor. El registro de personal requiere BANESCO_ENV=PROD.
3. Para otros entornos configurar RAPIDITO_CRM_ENABLED=1 en PHP únicamente tras verificar los permisos, la moneda de total_cobrado y que el código 16749 corresponde a Transferencia Bancaria. Con la opción habilitada el proxy existente también reserva las transferencias validadas antes de enviarlas a WispHub. Para desactivar todo el módulo configurar RAPIDITO_CRM_ENABLED=0.
4. Para recibir eventos generar RAPIDITO_CRM_WEBHOOK_KEY con al menos 32 bytes aleatorios y guardar el mismo valor en el emisor seguro. Configurar un POST HTTPS a /crm_inbox.php con el encabezado X-Rapidito-Key y contenido JSON. Si el plan de CRM Inbox no permite personalizar encabezados y campos, usar un adaptador de confianza o la carga manual. No incluir claves en el enlace ni en el navegador.

## Ejemplo ficticio de evento

~~~json
{
  "event": "ejemplo-100",
  "chat": "https://wifirapidito.crminbox.io/chat/100",
  "holder": "Cliente Prueba",
  "invoice": "123",
  "service": "99",
  "bank": "0102",
  "phone": "04120000000",
  "reference": "001234",
  "amount": "1234.56",
  "date": "2025-03-11"
}
~~~

Mapear un evento por comprobante. Solo event y chat son obligatorios en la recepción. Omitir campos desconocidos. Enviar cadenas para conservar los ceros iniciales. El receptor responde 202 al guardar y 200 para el mismo evento ya visto. No enviar imágenes ni conversaciones completas. La bandeja elimina entradas de más de 30 días al consultarla. Tras el envío a WispHub queda una marca sin datos del evento. El historial de pagos conserva los datos financieros por separado.

## Operación

- Comprobar en el chat el titular, la fecha, el teléfono emisor, el banco, la referencia y el monto en bolívares. Introducir el ID de factura de la API y el ID de servicio de WispHub. Las discrepancias de nombre, los pagos parciales, las transferencias que no sean Pago Móvil y las facturas en cero requieren revisión manual.
- Validar consulta Banesco con los últimos seis dígitos y exige un crédito único con fecha, importe y referencia coincidentes. El personal comprueba la equivalencia con la mensualidad y la moneda. El servidor no determina el tipo de cambio. No confirmar si hay diferencias. La autorización de pantalla caduca en cinco minutos y se consume una sola vez.
- Al confirmar se consulta de nuevo el estado y el saldo. Se solicita en WispHub registrar y activar con acción 1. Comprobar pago y servicio en WispHub antes de dar el caso por cerrado. La aceptación de una tarea asíncrona no garantiza la activación.
- Se bloquean repeticiones por factura o fecha y últimos seis dígitos, incluso con otro canal que use el mismo proxy. Puede haber coincidencias legítimas. Si hay un fallo después de reservar, conservar la reserva y contrastar la referencia en el banco y WispHub. Solo un administrador, tras documentar que no hubo registro ni tarea en curso y respaldar los archivos con las escrituras suspendidas, podrá retirar la línea correspondiente de transfer-claims.jsonl. No hay reintento automático ni protección contra operaciones externas que no usen este mecanismo.

## Pruebas sin red bancaria

Ejecutar `php tests/crm.php` y `node tests/crm-flow.mjs` desde la raíz. El segundo usa Node 24 con @php-wasm/node y @php-wasm/universal 3.1.72 instalados en un entorno de pruebas. Simula las consultas y el envío en memoria. Antes de habilitar, contrastar con ejemplos anonimizados de los formatos reales de fecha, referencia, estado, saldo y moneda.
