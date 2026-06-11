"""
web/app.py — Flask web app (Render Web Service).
El endpoint /api/cron/send es llamado por cron-job.org cada 5 min.
"""
import sys, os, csv, io, re, smtplib, ssl as ssl_mod
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from flask import (Flask, render_template, request, jsonify,
                   redirect, url_for, session, Response)
from functools import wraps
from shared.db import (
    get_conn, get_setting, set_setting, init_db, get_campaign_stats, ph
)
from dotenv import load_dotenv
load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev_secret_change_me")

# ─── Spam score ───────────────────────────────────────────────────────────────
SPAM_WORDS = {
    "free":3,"gratis":3,"winner":3,"ganador":3,"casino":3,"viagra":3,
    "make money":3,"ganar dinero":3,"click here":3,"you won":3,"ganaste":3,
    "100% free":3,"100% gratis":3,"act now":3,"actúa ahora":3,
    "limited time":3,"tiempo limitado":3,"urgent":3,"urgente":3,
    "guaranteed":3,"garantizado":3,"no cost":3,"sin costo":3,
    "risk free":3,"sin riesgo":3,"earn money":3,"ganar plata":3,
    "offer":2,"oferta":2,"discount":2,"descuento":2,"deal":2,
    "promotion":2,"promoción":2,"bonus":2,"bono":2,"cash":2,
    "money":2,"profit":2,"ganancia":2,"investment":2,"inversión":2,
    "million":2,"millón":2,"dear friend":2,"buy now":2,"compra ahora":2,
    "order now":2,"special":2,"especial":2,"amazing":2,"increíble":2,
    "opportunity":2,"oportunidad":2,
    "click":1,"clic":1,"visit":1,"visita":1,"free trial":1,
    "prueba gratis":1,"exclusive":1,"exclusivo":1,"save":1,"ahorra":1,
}

def calc_spam_score(subject, html_body, text_body):
    text = (subject + " " + html_body + " " + text_body).lower()
    hits, total = [], 0
    for word, pts in SPAM_WORDS.items():
        if word in text:
            count = text.count(word)
            hits.append({"word": word, "pts": pts, "count": count})
            total += pts * count
    extras = []
    if subject == subject.upper() and len(subject) > 5:
        total += 3; extras.append({"check": "Asunto TODO EN MAYÚSCULAS", "pts": 3})
    if text.count("!") > 3:
        total += 2; extras.append({"check": f"Muchos signos ! ({text.count('!')})", "pts": 2})
    if "$$" in text or "€€" in text:
        total += 3; extras.append({"check": "Símbolos de moneda repetidos", "pts": 3})
    cap_ratio = sum(1 for c in subject if c.isupper()) / max(len(subject), 1)
    if cap_ratio > 0.5:
        total += 2; extras.append({"check": "Muchas mayúsculas en asunto", "pts": 2})
    score = min(round(total / 2, 1), 10)
    level = "ok" if score < 3 else ("warning" if score < 6 else "danger")
    return {"score": score, "level": level, "hits": hits, "extras": extras}

# ─── Auth ─────────────────────────────────────────────────────────────────────
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

@app.route("/login", methods=["GET","POST"])
def login():
    error = None
    if request.method == "POST":
        if (request.form.get("username") == get_setting("login_user") and
                request.form.get("password") == get_setting("login_pass")):
            session["logged_in"] = True
            return redirect(url_for("index"))
        error = "Usuario o contraseña incorrectos"
    return render_template("login.html", error=error)

@app.route("/logout")
def logout():
    session.clear(); return redirect(url_for("login"))

# ─── Tracking pixel ───────────────────────────────────────────────────────────
PIXEL = (b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00'
         b'\xff\xff\xff\x00\x00\x00\x21\xf9\x04\x00\x00\x00\x00\x00'
         b'\x2c\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b')

@app.route("/track/open/<int:cid>/<path:email>")
def track_open(cid, email):
    try:
        with get_conn() as conn:
            c = conn.cursor()
            P = ph()
            c.execute(
                f"INSERT INTO opens (campaign_id,email,ip,user_agent) VALUES ({P},{P},{P},{P})",
                (cid, email,
                 request.headers.get("X-Forwarded-For", request.remote_addr),
                 request.headers.get("User-Agent","")[:200])
            )
    except Exception:
        pass
    return Response(PIXEL, mimetype="image/gif",
                    headers={"Cache-Control":"no-cache,no-store"})

# ─── Unsubscribe ──────────────────────────────────────────────────────────────
@app.route("/unsub/<int:cid>/<path:email>", methods=["GET","POST"])
def unsubscribe(cid, email):
    if request.method == "POST":
        try:
            P = ph()
            with get_conn() as conn:
                c = conn.cursor()
                if "postgres" in os.getenv("DATABASE_URL",""):
                    c.execute(
                        f"INSERT INTO unsubscribes (email,campaign_id) VALUES ({P},{P}) ON CONFLICT (email) DO NOTHING",
                        (email, cid)
                    )
                else:
                    c.execute(
                        f"INSERT OR IGNORE INTO unsubscribes (email,campaign_id) VALUES ({P},{P})",
                        (email, cid)
                    )
        except Exception:
            pass
        return render_template("unsub.html", email=email, done=True)
    return render_template("unsub.html", email=email, done=False, cid=cid)

# ─── Campaigns ────────────────────────────────────────────────────────────────
@app.route("/")
@login_required
def index():
    with get_conn() as conn:
        c = conn.cursor()
        c.execute("SELECT id,name,subject,status,created_at FROM campaigns ORDER BY id DESC")
        campaigns = c.fetchall()
    return render_template("index.html", campaigns=campaigns)

@app.route("/campaign/new")
@login_required
def campaign_new():
    return render_template("editor.html", campaign=None, stats=None)

@app.route("/campaign/<int:cid>")
@login_required
def campaign_edit(cid):
    with get_conn() as conn:
        c = conn.cursor()
        P = ph()
        c.execute(f"SELECT * FROM campaigns WHERE id={P}", (cid,))
        campaign = c.fetchone()
    stats = get_campaign_stats(cid)
    return render_template("editor.html", campaign=campaign, stats=stats)

@app.route("/api/campaign/save", methods=["POST"])
@login_required
def api_campaign_save():
    d = request.json
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        if d.get("id"):
            c.execute(
                f"UPDATE campaigns SET name={P},subject={P},html_body={P},text_body={P} WHERE id={P}",
                (d["name"],d["subject"],d["html_body"],d["text_body"],d["id"])
            )
            cid = d["id"]
        else:
            if "postgres" in os.getenv("DATABASE_URL",""):
                c.execute(
                    f"INSERT INTO campaigns (name,subject,html_body,text_body) VALUES ({P},{P},{P},{P}) RETURNING id",
                    (d["name"],d["subject"],d["html_body"],d["text_body"])
                )
                cid = c.fetchone()[0]
            else:
                c.execute(
                    f"INSERT INTO campaigns (name,subject,html_body,text_body) VALUES ({P},{P},{P},{P})",
                    (d["name"],d["subject"],d["html_body"],d["text_body"])
                )
                cid = c.lastrowid
    return jsonify({"ok": True, "id": cid})

@app.route("/api/campaign/delete/<int:cid>", methods=["POST"])
@login_required
def api_campaign_delete(cid):
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"DELETE FROM campaigns WHERE id={P}", (cid,))
        c.execute(f"DELETE FROM email_list WHERE campaign_id={P}", (cid,))
        c.execute(f"DELETE FROM send_log WHERE campaign_id={P}", (cid,))
        c.execute(f"DELETE FROM opens WHERE campaign_id={P}", (cid,))
    return jsonify({"ok": True})

# ─── Email list ───────────────────────────────────────────────────────────────
@app.route("/api/emails/import", methods=["POST"])
@login_required
def api_emails_import():
    cid = request.form.get("campaign_id")
    raw  = request.form.get("emails","")
    file = request.files.get("file")
    emails = []
    if file:
        content = file.read().decode("utf-8", errors="ignore")
        for row in csv.reader(io.StringIO(content)):
            if row:
                e = row[0].strip()
                if "@" in e: emails.append(e)
    for line in raw.splitlines():
        line = re.sub(r'[,;]','',line).strip()
        if "@" in line: emails.append(line)
    emails = list(dict.fromkeys(e.lower() for e in emails if e))
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"SELECT email FROM email_list WHERE campaign_id={P}", (cid,))
        existing = {r[0] for r in c.fetchall()}
        new_emails = [e for e in emails if e not in existing]
        c.executemany(
            f"INSERT INTO email_list (campaign_id,email) VALUES ({P},{P})",
            [(cid, e) for e in new_emails]
        )
    return jsonify({"ok":True,"imported":len(new_emails),"skipped":len(emails)-len(new_emails)})

@app.route("/api/emails/list/<int:cid>")
@login_required
def api_emails_list(cid):
    page = int(request.args.get("page",1)); per = 50
    status_filter = request.args.get("status","")
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        if status_filter:
            c.execute(f"SELECT COUNT(*) FROM email_list WHERE campaign_id={P} AND status={P}", (cid,status_filter))
            total = c.fetchone()[0]
            c.execute(f"SELECT id,email,status,sent_at,error,bounce_type FROM email_list WHERE campaign_id={P} AND status={P} ORDER BY id LIMIT 50 OFFSET {P}", (cid,status_filter,(page-1)*per))
        else:
            c.execute(f"SELECT COUNT(*) FROM email_list WHERE campaign_id={P}", (cid,))
            total = c.fetchone()[0]
            c.execute(f"SELECT id,email,status,sent_at,error,bounce_type FROM email_list WHERE campaign_id={P} ORDER BY id LIMIT 50 OFFSET {P}", (cid,(page-1)*per))
        rows = c.fetchall()
    return jsonify({"total":total,"page":page,"rows":[list(r) for r in rows]})

@app.route("/api/emails/reset/<int:cid>", methods=["POST"])
@login_required
def api_emails_reset(cid):
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"UPDATE email_list SET status='pending',sent_at=NULL,error=NULL,bounce_type=NULL WHERE campaign_id={P}", (cid,))
    return jsonify({"ok":True})

@app.route("/api/emails/delete-bounces/<int:cid>", methods=["POST"])
@login_required
def api_delete_bounces(cid):
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"DELETE FROM email_list WHERE campaign_id={P} AND bounce_type='hard'", (cid,))
    return jsonify({"ok":True})

# ─── Queue control ────────────────────────────────────────────────────────────
@app.route("/api/queue/start", methods=["POST"])
@login_required
def api_queue_start():
    cid = request.json.get("campaign_id")
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"UPDATE campaigns SET status='sending' WHERE id={P}", (cid,))
    return jsonify({"ok":True})

@app.route("/api/queue/stop", methods=["POST"])
@login_required
def api_queue_stop():
    cid = request.json.get("campaign_id")
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"UPDATE campaigns SET status='paused' WHERE id={P}", (cid,))
    return jsonify({"ok":True})

@app.route("/api/queue/status/<int:cid>")
@login_required
def api_queue_status(cid):
    stats = get_campaign_stats(cid)
    from shared.db import get_sent_today
    sent_today = get_sent_today(cid)
    with get_conn() as conn:
        c = conn.cursor()
        P = ph()
        c.execute(f"SELECT status FROM campaigns WHERE id={P}", (cid,))
        row = c.fetchone()
    campaign_status = row[0] if row else "unknown"
    return jsonify({
        "campaign_status": campaign_status,
        "sent_today": sent_today,
        "daily_limit": int(get_setting("daily_limit","300")),
        "interval_minutes": int(get_setting("interval_minutes","5")),
        **stats
    })

# ─── Stats + opens ────────────────────────────────────────────────────────────
@app.route("/api/stats/<int:cid>")
@login_required
def api_stats(cid):
    return jsonify(get_campaign_stats(cid))

@app.route("/api/opens/<int:cid>")
@login_required
def api_opens(cid):
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(
            f"SELECT email,opened_at,ip FROM opens WHERE campaign_id={P} ORDER BY opened_at DESC LIMIT 100",
            (cid,)
        )
        rows = c.fetchall()
    return jsonify([list(r) for r in rows])

@app.route("/api/unsubscribes")
@login_required
def api_unsubscribes():
    with get_conn() as conn:
        c = conn.cursor()
        c.execute("SELECT email,campaign_id,unsub_at FROM unsubscribes ORDER BY unsub_at DESC LIMIT 200")
        rows = c.fetchall()
    return jsonify([list(r) for r in rows])

@app.route("/api/logs/<int:cid>")
@login_required
def api_logs(cid):
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(
            f"SELECT email,status,timestamp,error FROM send_log WHERE campaign_id={P} ORDER BY id DESC LIMIT 150",
            (cid,)
        )
        rows = c.fetchall()
    return jsonify([list(r) for r in rows])

# ─── Spam score ───────────────────────────────────────────────────────────────
@app.route("/api/spam-score", methods=["POST"])
@login_required
def api_spam_score():
    d = request.json
    return jsonify(calc_spam_score(
        d.get("subject",""), d.get("html_body",""), d.get("text_body","")
    ))

# ─── Settings ─────────────────────────────────────────────────────────────────
@app.route("/settings")
@login_required
def settings_page():
    keys = ["smtp_host","smtp_port","smtp_user","smtp_pass","smtp_from",
            "smtp_from_name","daily_limit","interval_minutes",
            "login_user","login_pass","app_url"]
    cfg = {k: get_setting(k) for k in keys}
    return render_template("settings.html", cfg=cfg)

@app.route("/api/settings/save", methods=["POST"])
@login_required
def api_settings_save():
    allowed = ["smtp_host","smtp_port","smtp_user","smtp_pass","smtp_from",
               "smtp_from_name","daily_limit","interval_minutes",
               "login_user","login_pass","app_url"]
    for k in allowed:
        if k in request.json:
            set_setting(k, request.json[k])
    return jsonify({"ok":True})

@app.route("/api/settings/cron-url")
@login_required
def api_cron_url():
    token   = os.getenv("CRON_TOKEN", "VER_EN_RENDER_ENV_VARS")
    app_url = get_setting("app_url","").rstrip("/") or request.host_url.rstrip("/")
    return jsonify({"url": f"{app_url}/api/cron/send?token={token}"})

@app.route("/api/settings/test-smtp", methods=["POST"])
@login_required
def api_test_smtp():
    import smtplib, ssl as ssl_mod
    try:
        ctx = ssl_mod.create_default_context()
        with smtplib.SMTP(get_setting("smtp_host"), int(get_setting("smtp_port","587")), timeout=10) as s:
            s.ehlo(); s.starttls(context=ctx)
            s.login(get_setting("smtp_user"), get_setting("smtp_pass"))
        return jsonify({"ok":True,"msg":"Conexión SMTP exitosa ✓"})
    except Exception as e:
        return jsonify({"ok":False,"msg":str(e)})

# ─── Cron endpoint (llamado por cron-job.org cada 5 min) ─────────────────────
HARD_BOUNCE_CODES = {550,551,552,553,554,521,525}
HARD_BOUNCE_MSGS  = ["user unknown","no such user","invalid address",
                     "does not exist","mailbox not found","address rejected",
                     "undeliverable","bad destination"]

def classify_bounce(err):
    try:
        if int(err[:3]) in HARD_BOUNCE_CODES: return "hard"
    except Exception: pass
    return "hard" if any(m in err.lower() for m in HARD_BOUNCE_MSGS) else "soft"

@app.route("/api/cron/send")
def cron_send():
    # Verificar token secreto
    token = request.args.get("token","")
    expected = os.getenv("CRON_TOKEN","")
    if not expected or token != expected:
        return jsonify({"ok": False, "msg": "unauthorized"}), 401

    P = ph()
    is_pg = "postgres" in os.getenv("DATABASE_URL","")

    # Buscar campaña activa
    with get_conn() as conn:
        c = conn.cursor()
        c.execute("SELECT id FROM campaigns WHERE status='sending' LIMIT 1")
        row = c.fetchone()
    if not row:
        return jsonify({"ok": True, "msg": "no active campaign"})

    cid = row[0]

    # Chequear límite diario
    from shared.db import get_sent_today
    sent_today  = get_sent_today(cid)
    daily_limit = int(get_setting("daily_limit","300"))
    if sent_today >= daily_limit:
        return jsonify({"ok": True, "msg": f"daily limit reached {sent_today}/{daily_limit}"})

    # Siguiente email pendiente
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"""
            SELECT el.id, el.email FROM email_list el
            WHERE el.campaign_id={P} AND el.status='pending'
              AND el.email NOT IN (SELECT email FROM unsubscribes)
            ORDER BY el.id LIMIT 1
        """, (cid,))
        row = c.fetchone()

    if not row:
        with get_conn() as conn:
            c = conn.cursor()
            c.execute(f"UPDATE campaigns SET status='done' WHERE id={P}", (cid,))
        return jsonify({"ok": True, "msg": "campaign completed"})

    eid, email = row[0], row[1]

    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"SELECT subject,html_body,text_body FROM campaigns WHERE id={P}", (cid,))
        camp = c.fetchone()

    subject, html_body, text_body = camp[0], camp[1], camp[2]
    app_url   = get_setting("app_url","").rstrip("/")
    from_addr = get_setting("smtp_from")
    from_name = get_setting("smtp_from_name")

    # Construir mensaje
    unsub_url  = f"{app_url}/unsub/{cid}/{email}"
    track_url  = f"{app_url}/track/open/{cid}/{email}"
    pixel      = f'<img src="{track_url}" width="1" height="1" style="display:none" alt="">'
    unsub_html = (f'<div style="text-align:center;padding:20px 0;font-size:11px;color:#999;">'
                  f'Para darte de baja <a href="{unsub_url}" style="color:#999;">hacé clic aquí</a>.</div>')

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = formataddr((from_name, from_addr))
    msg["To"]      = email
    msg["List-Unsubscribe"]      = f"<{unsub_url}>"
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.attach(MIMEText(text_body + f"\n\n---\nDarte de baja: {unsub_url}", "plain", "utf-8"))
    msg.attach(MIMEText(html_body + unsub_html + pixel, "html", "utf-8"))

    try:
        ctx = ssl_mod.create_default_context()
        with smtplib.SMTP(get_setting("smtp_host"), int(get_setting("smtp_port","587")), timeout=30) as srv:
            srv.ehlo(); srv.starttls(context=ctx)
            srv.login(get_setting("smtp_user"), get_setting("smtp_pass"))
            srv.sendmail(from_addr, email, msg.as_string())

        with get_conn() as conn:
            c = conn.cursor()
            c.execute(
                f"UPDATE email_list SET status='sent',sent_at=NOW() WHERE id={P}" if is_pg else
                f"UPDATE email_list SET status='sent',sent_at=datetime('now') WHERE id={P}", (eid,))
            c.execute(f"INSERT INTO send_log (campaign_id,email,status) VALUES ({P},{P},{P})", (cid,email,"sent"))
        return jsonify({"ok": True, "msg": f"sent to {email}", "today": sent_today+1, "limit": daily_limit})

    except smtplib.SMTPRecipientsRefused as e:
        err = str(e); bounce = classify_bounce(err)
        with get_conn() as conn:
            c = conn.cursor()
            c.execute(f"UPDATE email_list SET status='failed',error={P},bounce_type={P} WHERE id={P}", (err[:200],bounce,eid))
            c.execute(f"INSERT INTO send_log (campaign_id,email,status,error) VALUES ({P},{P},{P},{P})", (cid,email,f"bounce_{bounce}",err[:200]))
        return jsonify({"ok": True, "msg": f"bounce {bounce}: {email}"})

    except Exception as e:
        err = str(e)
        with get_conn() as conn:
            c = conn.cursor()
            c.execute(f"UPDATE email_list SET status='failed',error={P} WHERE id={P}", (err[:200],eid))
            c.execute(f"INSERT INTO send_log (campaign_id,email,status,error) VALUES ({P},{P},{P},{P})", (cid,email,"failed",err[:200]))
        return jsonify({"ok": False, "msg": f"smtp error: {err[:100]}"}), 500

# ─── Init ─────────────────────────────────────────────────────────────────────
init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT",5050)), debug=False)
