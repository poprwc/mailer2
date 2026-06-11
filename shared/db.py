"""
shared/db.py — Capa de base de datos compartida entre web y worker.
Usa PostgreSQL en producción (DATABASE_URL), SQLite en local.
"""
import os, psycopg2, psycopg2.extras
from contextlib import contextmanager
from urllib.parse import urlparse

DATABASE_URL = os.getenv("DATABASE_URL", "")

def _is_pg():
    return DATABASE_URL.startswith("postgres")

@contextmanager
def get_conn():
    if _is_pg():
        conn = psycopg2.connect(DATABASE_URL, sslmode="require")
        conn.autocommit = False
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        import sqlite3
        conn = sqlite3.connect("mailer.db")
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

def ph():
    """Placeholder: %s para PG, ? para SQLite."""
    return "%s" if _is_pg() else "?"

def init_db():
    """Crea todas las tablas si no existen."""
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS campaigns (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                subject TEXT NOT NULL,
                html_body TEXT NOT NULL,
                text_body TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT NOW(),
                status TEXT DEFAULT 'draft'
            )
        """ if _is_pg() else """
            CREATE TABLE IF NOT EXISTS campaigns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                subject TEXT NOT NULL,
                html_body TEXT NOT NULL,
                text_body TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now')),
                status TEXT DEFAULT 'draft'
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS email_list (
                id SERIAL PRIMARY KEY,
                campaign_id INTEGER REFERENCES campaigns(id) ON DELETE CASCADE,
                email TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                sent_at TIMESTAMP,
                error TEXT,
                bounce_type TEXT
            )
        """ if _is_pg() else """
            CREATE TABLE IF NOT EXISTS email_list (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id INTEGER,
                email TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                sent_at TEXT,
                error TEXT,
                bounce_type TEXT
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS send_log (
                id SERIAL PRIMARY KEY,
                campaign_id INTEGER,
                email TEXT,
                status TEXT,
                timestamp TIMESTAMP DEFAULT NOW(),
                error TEXT
            )
        """ if _is_pg() else """
            CREATE TABLE IF NOT EXISTS send_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id INTEGER,
                email TEXT,
                status TEXT,
                timestamp TEXT DEFAULT (datetime('now')),
                error TEXT
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS opens (
                id SERIAL PRIMARY KEY,
                campaign_id INTEGER,
                email TEXT,
                opened_at TIMESTAMP DEFAULT NOW(),
                ip TEXT,
                user_agent TEXT
            )
        """ if _is_pg() else """
            CREATE TABLE IF NOT EXISTS opens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id INTEGER,
                email TEXT,
                opened_at TEXT DEFAULT (datetime('now')),
                ip TEXT,
                user_agent TEXT
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS unsubscribes (
                id SERIAL PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                campaign_id INTEGER,
                unsub_at TIMESTAMP DEFAULT NOW()
            )
        """ if _is_pg() else """
            CREATE TABLE IF NOT EXISTS unsubscribes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                campaign_id INTEGER,
                unsub_at TEXT DEFAULT (datetime('now'))
            )
        """)
        # Default settings
        defaults = {
            "smtp_host": "", "smtp_port": "587",
            "smtp_user": "", "smtp_pass": "",
            "smtp_from": "", "smtp_from_name": "",
            "daily_limit": "300", "interval_minutes": "5",
            "login_user": "admin", "login_pass": "admin123",
            "app_url": "", "worker_running": "0",
        }
        for k, v in defaults.items():
            try:
                c.execute(
                    f"INSERT INTO settings (key, value) VALUES ({P},{P}) ON CONFLICT (key) DO NOTHING"
                    if _is_pg() else
                    f"INSERT OR IGNORE INTO settings (key, value) VALUES ({P},{P})",
                    (k, v)
                )
            except Exception:
                pass
        # Indexes
        for idx_sql in [
            "CREATE INDEX IF NOT EXISTS idx_email_list_campaign ON email_list(campaign_id)",
            "CREATE INDEX IF NOT EXISTS idx_email_list_status ON email_list(campaign_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_opens_campaign ON opens(campaign_id)",
            "CREATE INDEX IF NOT EXISTS idx_send_log_campaign ON send_log(campaign_id)",
        ]:
            try:
                c.execute(idx_sql)
            except Exception:
                pass

def get_setting(key, default=""):
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(f"SELECT value FROM settings WHERE key={ph()}", (key,))
        row = c.fetchone()
        return (row[0] if row else default) or default

def set_setting(key, value):
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        if _is_pg():
            c.execute(
                f"INSERT INTO settings (key,value) VALUES ({P},{P}) ON CONFLICT (key) DO UPDATE SET value={P}",
                (key, value, value)
            )
        else:
            c.execute(f"INSERT OR REPLACE INTO settings (key,value) VALUES ({P},{P})", (key, value))

def get_campaign_stats(cid):
    with get_conn() as conn:
        c = conn.cursor()
        P = ph()
        c.execute(f"SELECT COUNT(*) FROM email_list WHERE campaign_id={P}", (cid,))
        total = c.fetchone()[0]
        c.execute(f"SELECT COUNT(*) FROM email_list WHERE campaign_id={P} AND status='pending'", (cid,))
        pending = c.fetchone()[0]
        c.execute(f"SELECT COUNT(*) FROM email_list WHERE campaign_id={P} AND status='sent'", (cid,))
        sent = c.fetchone()[0]
        c.execute(f"SELECT COUNT(*) FROM email_list WHERE campaign_id={P} AND status='failed'", (cid,))
        failed = c.fetchone()[0]
        c.execute(f"SELECT COUNT(*) FROM email_list WHERE campaign_id={P} AND bounce_type IS NOT NULL", (cid,))
        bounced = c.fetchone()[0]
        c.execute(f"SELECT COUNT(DISTINCT email) FROM opens WHERE campaign_id={P}", (cid,))
        unique_opens = c.fetchone()[0]
        c.execute(f"SELECT COUNT(*) FROM opens WHERE campaign_id={P}", (cid,))
        total_opens = c.fetchone()[0]
        c.execute(f"SELECT COUNT(*) FROM unsubscribes WHERE campaign_id={P}", (cid,))
        unsubs = c.fetchone()[0]
        return {
            "total": total, "pending": pending, "sent": sent,
            "failed": failed, "bounced": bounced,
            "unique_opens": unique_opens, "total_opens": total_opens,
            "unsubs": unsubs,
            "open_rate": round(unique_opens / max(sent, 1) * 100, 1),
            "unsub_rate": round(unsubs / max(sent, 1) * 100, 1),
            "bounce_rate": round(bounced / max(sent, 1) * 100, 1),
        }

def get_sent_today(cid):
    P = ph()
    with get_conn() as conn:
        c = conn.cursor()
        if _is_pg():
            c.execute(
                f"SELECT COUNT(*) FROM send_log WHERE campaign_id={P} AND timestamp::date = CURRENT_DATE",
                (cid,)
            )
        else:
            c.execute(
                f"SELECT COUNT(*) FROM send_log WHERE campaign_id={P} AND date(timestamp)=date('now')",
                (cid,)
            )
        return c.fetchone()[0]
