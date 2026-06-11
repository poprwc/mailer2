"""
worker/worker.py — Background Worker para Render.
Corre 24/7 independiente de la web app.
Envía emails de la cola: 1 cada N minutos, máx 300/día.
Nunca duerme (Render Background Worker).
"""
import sys, os, time, smtplib, ssl, logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from shared.db import (
    get_conn, get_setting, set_setting, get_sent_today, init_db, ph
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [WORKER] %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
log = logging.getLogger("worker")

# ─── Bounce classifier ───────────────────────────────────────────────────────
HARD_BOUNCE_CODES = {550, 551, 552, 553, 554, 521, 525}
HARD_BOUNCE_MSGS  = [
    "user unknown", "no such user", "invalid address",
    "does not exist", "mailbox not found", "address rejected",
    "undeliverable", "bad destination"
]

def classify_bounce(err_str):
    err_lower = err_str.lower()
    try:
        code = int(err_str[:3])
        if code in HARD_BOUNCE_CODES:
            return "hard"
    except Exception:
        pass
    if any(m in err_lower for m in HARD_BOUNCE_MSGS):
        return "hard"
    return "soft"

# ─── Build email ─────────────────────────────────────────────────────────────
def build_message(to_email, subject, html_body, text_body, campaign_id, app_url):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    from_addr  = get_setting("smtp_from")
    from_name  = get_setting("smtp_from_name")
    msg["From"] = formataddr((from_name, from_addr))
    msg["To"]   = to_email

    # Unsubscribe header (RFC 8058)
    unsub_url = f"{app_url}/unsub/{campaign_id}/{to_email}"
    msg["List-Unsubscribe"]       = f"<{unsub_url}>"
    msg["List-Unsubscribe-Post"]  = "List-Unsubscribe=One-Click"

    # Tracking pixel
    track_url = f"{app_url}/track/open/{campaign_id}/{to_email}"
    pixel = f'<img src="{track_url}" width="1" height="1" style="display:none" alt="">'

    # Inject unsubscribe link + pixel into HTML
    unsub_link = (
        f'<div style="text-align:center;padding:20px 0;font-size:11px;color:#999;">'
        f'Si no querés recibir más emails, '
        f'<a href="{unsub_url}" style="color:#999;">hacé clic aquí para darte de baja</a>.'
        f'</div>'
    )
    html_final = html_body + unsub_link + pixel

    # Plain text fallback with unsub
    text_final = text_body + f"\n\n---\nPara darte de baja: {unsub_url}"

    msg.attach(MIMEText(text_final, "plain", "utf-8"))
    msg.attach(MIMEText(html_final, "html",  "utf-8"))
    return msg

# ─── Send one email ───────────────────────────────────────────────────────────
def send_one():
    """Intenta enviar el siguiente email pendiente. Retorna True si envió algo."""
    # Buscar campaña activa
    with get_conn() as conn:
        c = conn.cursor()
        P = ph()
        c.execute(f"SELECT id FROM campaigns WHERE status='sending' LIMIT 1")
        row = c.fetchone()
    if not row:
        return False

    cid = row[0]

    # Chequear límite diario
    sent_today = get_sent_today(cid)
    daily_limit = int(get_setting("daily_limit", "300"))
    if sent_today >= daily_limit:
        log.info(f"Límite diario alcanzado ({sent_today}/{daily_limit}) para campaña {cid}. Esperando mañana.")
        return False

    # Obtener siguiente pendiente (skip unsubscribed)
    with get_conn() as conn:
        c = conn.cursor()
        P = ph()
        c.execute(f"""
            SELECT el.id, el.email
            FROM email_list el
            WHERE el.campaign_id={P}
              AND el.status='pending'
              AND el.email NOT IN (SELECT email FROM unsubscribes)
            ORDER BY el.id
            LIMIT 1
        """, (cid,))
        row = c.fetchone()

    if not row:
        # Campaña terminada
        with get_conn() as conn:
            c = conn.cursor()
            P = ph()
            c.execute(f"UPDATE campaigns SET status='done' WHERE id={P}", (cid,))
        log.info(f"Campaña {cid} completada.")
        return False

    eid, email = row[0], row[1]

    # Obtener datos campaña
    with get_conn() as conn:
        c = conn.cursor()
        P = ph()
        c.execute(f"SELECT subject, html_body, text_body FROM campaigns WHERE id={P}", (cid,))
        camp = c.fetchone()

    subject, html_body, text_body = camp[0], camp[1], camp[2]
    app_url = get_setting("app_url", "").rstrip("/")

    smtp_host = get_setting("smtp_host")
    smtp_port = int(get_setting("smtp_port", "587"))
    smtp_user = get_setting("smtp_user")
    smtp_pass = get_setting("smtp_pass")

    try:
        msg = build_message(email, subject, html_body, text_body, cid, app_url)
        ctx = ssl.create_default_context()
        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as srv:
            srv.ehlo()
            srv.starttls(context=ctx)
            srv.login(smtp_user, smtp_pass)
            srv.sendmail(get_setting("smtp_from"), email, msg.as_string())

        with get_conn() as conn:
            c = conn.cursor()
            P = ph()
            c.execute(
                f"UPDATE email_list SET status='sent', sent_at=NOW() WHERE id={P}" if "postgres" in os.getenv("DATABASE_URL","") else
                f"UPDATE email_list SET status='sent', sent_at=datetime('now') WHERE id={P}",
                (eid,)
            )
            c.execute(
                f"INSERT INTO send_log (campaign_id,email,status) VALUES ({P},{P},{P})",
                (cid, email, "sent")
            )
        log.info(f"✓ Enviado [{sent_today+1}/{daily_limit}] → {email}")
        return True

    except smtplib.SMTPRecipientsRefused as e:
        err = str(e)
        bounce = classify_bounce(err)
        with get_conn() as conn:
            c = conn.cursor()
            P = ph()
            c.execute(
                f"UPDATE email_list SET status='failed', error={P}, bounce_type={P} WHERE id={P}",
                (err[:200], bounce, eid)
            )
            c.execute(
                f"INSERT INTO send_log (campaign_id,email,status,error) VALUES ({P},{P},{P},{P})",
                (cid, email, f"bounce_{bounce}", err[:200])
            )
        log.warning(f"✗ Bounce {bounce}: {email} — {err[:80]}")
        return True  # Avanzar al siguiente

    except Exception as e:
        err = str(e)
        with get_conn() as conn:
            c = conn.cursor()
            P = ph()
            c.execute(
                f"UPDATE email_list SET status='failed', error={P} WHERE id={P}",
                (err[:200], eid)
            )
            c.execute(
                f"INSERT INTO send_log (campaign_id,email,status,error) VALUES ({P},{P},{P},{P})",
                (cid, email, "failed", err[:200])
            )
        log.error(f"✗ Error enviando {email}: {err[:100]}")
        return True  # Avanzar al siguiente

# ─── Main loop ────────────────────────────────────────────────────────────────
def main():
    log.info("Worker iniciado. Esperando campañas...")
    init_db()

    while True:
        try:
            interval = int(get_setting("interval_minutes", "5"))
            sent = send_one()
            if sent:
                # Esperar el intervalo configurado
                log.info(f"Próximo envío en {interval} min.")
                time.sleep(interval * 60)
            else:
                # No hay nada que enviar, revisar cada 60 seg
                time.sleep(60)
        except Exception as e:
            log.error(f"Error en loop principal: {e}")
            time.sleep(30)

if __name__ == "__main__":
    main()
