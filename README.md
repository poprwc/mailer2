# Campaign Mailer v2.0.0
Email marketing app — web UI + background worker separados en Render.

## Arquitectura
```
Render Web Service  → UI (puede dormir, no importa)
Render Worker       → Envía emails 24/7, nunca duerme
PostgreSQL (Render) → Base de datos compartida
```

## Deploy en Render (5 pasos)

### 1. Subir a GitHub
```bash
git init
git add .
git commit -m "Campaign Mailer v2.0.0"
git remote add origin https://github.com/TU_USER/campaign-mailer.git
git push -u origin main
```

### 2. Crear servicios en Render
- Ir a https://dashboard.render.com
- New → Blueprint
- Conectar tu repo de GitHub
- Render detecta el `render.yaml` y crea automáticamente:
  - Web Service (campaign-mailer-web)
  - Background Worker (campaign-mailer-worker)
  - PostgreSQL database (campaign-mailer-db)

### 3. Esperar el deploy (~3-5 min)
Render instala dependencias y arranca ambos servicios.

### 4. Configurar la app
- Abrir la URL del Web Service (ej: https://campaign-mailer-web.onrender.com)
- Login: admin / admin123
- Ir a Configuración:
  - Configurar SMTP
  - Poner la URL pública en "App URL" (para tracking y unsubscribe)
  - Cambiar contraseña

### 5. Compartir URL con el cliente
- Darle la URL del web service
- Crear un usuario/contraseña para él en Configuración

## Config SMTP recomendada

### Gmail (App Password)
```
Host: smtp.gmail.com
Puerto: 587
Usuario: tu@gmail.com
Password: xxxx xxxx xxxx xxxx  ← App Password (no tu contraseña real)
```
Activar: myaccount.google.com → Seguridad → Contraseñas de aplicaciones

### SendGrid (recomendado para volumen)
```
Host: smtp.sendgrid.net
Puerto: 587
Usuario: apikey
Password: SG.xxxxxxxxxxxxx  ← tu API key
```

## Estructura del proyecto
```
mailer/
├── render.yaml           ← Define los 3 servicios automáticamente
├── requirements.txt
├── shared/
│   └── db.py             ← Capa DB compartida (PG + SQLite)
├── worker/
│   └── worker.py         ← Proceso de envío 24/7
└── web/
    ├── app.py            ← Flask web app
    └── templates/
        ├── base.html
        ├── login.html
        ├── unsub.html    ← Página de baja
        ├── index.html    ← Lista campañas
        ├── editor.html   ← Editor + stats + spam score
        └── settings.html
```

## Funciones incluidas
- ✅ Editor HTML con vista previa
- ✅ Texto plano alternativo
- ✅ Spam score en tiempo real (0-10)
- ✅ Importar emails CSV o paste
- ✅ Cola automática: 1 cada N minutos, max N/día
- ✅ Worker independiente (nunca se detiene)
- ✅ Tracking de apertura (pixel 1x1)
- ✅ Unsubscribe con 1 clic + página de confirmación
- ✅ Header List-Unsubscribe (RFC 8058)
- ✅ Bounce detection (hard/soft)
- ✅ Dashboard con open rate, bounce rate, unsub rate
- ✅ Log en tiempo real
- ✅ Paginación de lista de emails
- ✅ Filtrar por estado (enviados/pendientes/fallidos)
- ✅ Borrar hard bounces
- ✅ Resetear campaña para reenviar
- ✅ Pausa/reanuda campaña
- ✅ Continúa donde quedó al reiniciar

## Notas importantes
- El **worker** continúa donde quedó aunque la web duerma o se reinicie
- Todo el estado vive en PostgreSQL — si el worker se reinicia, retoma automáticamente
- Los emails en unsubscribes son saltados automáticamente por el worker
- Hard bounces quedan marcados para que los puedas eliminar
