import { useState } from 'react';

const fields = [
    ['chat', 'Enlace al chat', 'url', 'https://wifirapidito.crminbox.io/chat/…'],
    ['holder', 'Titular en WispHub'],
    ['invoice', 'N.º de factura'],
    ['service', 'ID de servicio'],
    ['bank', 'Código del banco emisor', 'text', '0102'],
    ['phone', 'Teléfono emisor', 'tel', '04XXXXXXXXX'],
    ['date', 'Fecha de pago', 'date'],
    ['reference', 'Referencia completa o últimos 6 dígitos'],
    ['amount', 'Monto en Bs. sin separador de miles', 'text', '23724,16'],
];

async function request(data) {
    const response = await fetch('/validated_payments.php', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Rapidito-CRM': '1' },
        body: JSON.stringify(data),
    });
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || 'No se pudo consultar el servidor.');
    return result;
}

export default function CrmPayment({ onSubmitted }) {
    const [items, setItems] = useState([]);
    const [form, setForm] = useState({});
    const [review, setReview] = useState(null);
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState('');
    const [checked, setChecked] = useState(false);

    function edit(next) {
        setForm(next);
        setReview(null);
        setChecked(false);
        setNotice('');
    }

    async function run(action) {
        if (busy) return;
        setBusy(true);
        setNotice('');
        try {
            if (action === 'inbox') {
                const { items: rows } = await request({ action });
                setItems(rows);
                setNotice(rows.length ? 'Elige un comprobante.' : 'Sin entradas nuevas. Puedes completar el formulario.');
            } else if (action === 'validate') {
                const result = await request({ ...form, action });
                if (!result.token) throw new Error('Validación incompleta.');
                setReview(result);
            } else if (review && checked) {
                const result = await request({ action, token: review.token, event: form.event });
                setItems(items.filter(item => item.event !== form.event));
                edit({});
                setNotice(result.message);
                onSubmitted();
            }
        } catch (err) {
            setReview(null);
            setChecked(false);
            setNotice(action === 'register' ? 'Antes de reintentar, revisa WispHub. ' + err.message : err.message);
        } finally {
            setBusy(false);
        }
    }

    return (
        <details className="rounded-2xl border border-white/10 bg-slate-900 p-5 text-sm text-white">
            <summary className="cursor-pointer font-semibold">CRM Inbox · Revisar un Pago Móvil</summary>
            <fieldset disabled={busy} className="mt-4 space-y-4">
                <div className="flex flex-wrap items-center gap-3">
                    <button type="button" className="secondary-action" onClick={() => run('inbox')}>Consultar bandeja</button>
                    <select aria-label="Comprobante" className="rounded-lg bg-slate-800 p-3" value={form.event || ''}
                        onChange={e => edit(items.find(item => item.event === e.target.value) || {})}>
                        <option value="">Carga manual</option>
                        {items.map(item => <option key={item.event} value={item.event}>
                            Chat {item.chat.split('/').pop()} · {item.holder || item.reference || item.event.slice(0, 8)}
                        </option>)}
                    </select>
                    {/^https:\/\/wifirapidito\.crminbox\.io\/chat\/\d+$/.test(form.chat) &&
                        <a className="text-cyan-300 underline" href={form.chat} target="_blank" rel="noreferrer">Ver comprobante en CRM Inbox</a>}
                </div>
                <form onSubmit={e => { e.preventDefault(); if (!review) run('validate'); }}>
                    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                        {fields.map(([key, label, type, placeholder]) => (
                            <label key={key} className="grid gap-1 text-slate-300">{label}
                                <input required autoComplete="off" type={type || 'text'} placeholder={placeholder}
                                    readOnly={key === 'chat' && !!form.event}
                                    className="min-w-0 rounded-lg border border-white/10 bg-slate-800 p-3 text-white"
                                    value={form[key] || ''} onChange={e => edit({ ...form, [key]: e.target.value })} />
                            </label>
                        ))}
                    </div>
                    {!review && <button className="mt-4 rounded-lg bg-cyan-700 px-4 py-3">Validar con Banesco</button>}
                </form>
                {review && <div className="space-y-3 rounded-xl bg-slate-800 p-4">
                    <p>Abono confirmado por Banesco · Bs. {review.amount} · {review.date} · Ref. …{review.reference}</p>
                    <p>{review.name} · Factura #{form.invoice} · Servicio #{form.service} · Total en WispHub {review.total}</p>
                    <label className="block"><input type="checkbox" checked={checked} onChange={e => setChecked(e.target.checked)} /> Revisé el comprobante, el titular, la conversión de moneda y la cobertura total de esta factura.</label>
                    <button type="button" disabled={!checked} className="rounded-lg bg-emerald-700 px-4 py-3 disabled:opacity-50"
                        onClick={() => run('register')}>Registrar transferencia bancaria y activar servicio</button>
                </div>}
            </fieldset>
            <p role="status" className="mt-2">{busy ? 'Consultando…' : notice}</p>
        </details>
    );
}
