"""
Core Views for DeepVision Django Application.
Provides:
- Dashboard (real database statistics, camera cards, recent alerts)
- Help & Support documentation
- DeepVision Assistant API (grounded domain assistant)
- User Profile view
"""
import os
import json
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)
from django.shortcuts import render, redirect
from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import ensure_csrf_cookie
from django.db import connection, close_old_connections, OperationalError, InterfaceError
from apps.accounts.decorators import login_required
from apps.cameras.models import Camera
from apps.alerts.models import Alert, IncidentCase
from apps.recordings.models import Recording
from apps.evidence.models import Evidence
from apps.notifications.models import Notification
from apps.core.chatbot_service import answer_query
from apps.core.rate_limiter import ratelimit
from apps.ai.engine import get_engine_health


@login_required
def dashboard_view(request):
    """
    Renders the DeepVision SOC Dashboard with scoped SQLite database statistics.
    """
    from apps.cameras.views import get_accessible_cameras_qs

    user_cameras = list(get_accessible_cameras_qs(request.user))
    total_cameras = len(user_cameras)
    online_cameras = sum(1 for c in user_cameras if c.status == 'online')
    active_cameras = sum(1 for c in user_cameras if c.is_active)

    uid = request.user.id
    new_alerts_count = Alert.objects.filter(user_id=uid, status__in=['new', 'unresolved', 'active', 'OPEN']).count()
    high_critical_count = Alert.objects.filter(user_id=uid, severity__in=['high', 'critical', 'HIGH', 'CRITICAL']).count()
    total_recordings = Recording.objects.filter(user_id=uid).count()
    total_evidence = Evidence.objects.filter(user_id=uid).count()
    total_cases = IncidentCase.objects.filter(user_id=uid).count()
    unread_notifications = Notification.objects.filter(user_id=uid, is_read=False).count()

    recent_alerts = list(Alert.objects.filter(user_id=uid).select_related('camera').order_by('-id')[:5])
    recent_recordings = list(Recording.objects.filter(user_id=uid).select_related('camera').order_by('-id')[:4])

    context = {
        'cameras': user_cameras,
        'user_cameras': user_cameras,
        'total_cameras': total_cameras,
        'online_cameras': online_cameras,
        'active_cameras': active_cameras,
        'new_alerts_count': new_alerts_count,
        'high_critical_count': high_critical_count,
        'total_recordings': total_recordings,
        'total_evidence': total_evidence,
        'total_cases': total_cases,
        'unread_notifications': unread_notifications,
        'recent_alerts': recent_alerts,
        'recent_recordings': recent_recordings,
    }
    return render(request, 'pages/dashboard/index.html', context)


@login_required
def help_view(request):
    """
    Renders the DeepVision Help & Documentation portal.
    """
    return render(request, 'pages/help/index.html')


@login_required
@ratelimit(scope="assistant", limit=30, window=60)
@require_http_methods(["POST"])
def assistant_chat_view(request):
    """
    API endpoint for DeepVision Assistant.
    Enforces deterministic, domain-grounded surveillance responses.
    """
    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else {}
    except Exception:
        data = {}

    message = str(data.get("message", "") or "").strip()
    if not message:
        return JsonResponse({"success": False, "error": "Message is required."}, status=400)
    if len(message) > 1000:
        return JsonResponse({"success": False, "error": "Message exceeds maximum allowed length (1000 characters)."}, status=400)

    reply = answer_query(message)
    return JsonResponse({"success": True, "reply": reply})


@login_required
def profile_view(request):
    """
    Renders user profile details.
    """
    return render(request, 'profile.html', {'user': request.user})


import time as _time

_SCHEMA_CHECK_CACHE = {"verified": False, "tables_count": 0, "checked_at": 0.0}
_SCHEMA_CHECK_TTL_SECONDS = 60.0


def liveness_check_view(request):
    """
    Lightweight process liveness probe (zero database dependency).
    Confirms the Django/Gunicorn web worker is alive and responding.
    """
    return JsonResponse({
        "status": "alive",
        "django_app": "online",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }, status=200)


def health_check_view(request):
    """
    Django Application & System Readiness/Health Endpoint.
    Distinguishes liveness, database connectivity, cached schema readiness,
    email delivery readiness, and surveillance engine state cleanly without
    expensive catalog introspection on every probe.
    """
    db_ok = False
    for attempt in range(2):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                row = cursor.fetchone()
                db_ok = (row is not None and row[0] == 1)
            break
        except (OperationalError, InterfaceError) as e:
            if attempt == 0:
                close_old_connections()
                continue
            logger.error(f"Health check DB connection error: {type(e).__name__}: {e}")
            db_ok = False
        except Exception as e:
            logger.error(f"Health check DB connection error: {type(e).__name__}: {e}")
            db_ok = False

    db_vendor = getattr(connection, 'vendor', 'unknown')
    tables_count = int(_SCHEMA_CHECK_CACHE.get("tables_count") or 0)
    schema_ready = False
    required_core_tables = {'users', 'cameras', 'alerts'}

    if db_ok:
        now_mono = _time.monotonic()
        force_schema_probe = (request.GET.get("deep") == "1")
        if (
            not force_schema_probe
            and _SCHEMA_CHECK_CACHE.get("verified")
            and (now_mono - float(_SCHEMA_CHECK_CACHE.get("checked_at") or 0.0)) < _SCHEMA_CHECK_TTL_SECONDS
        ):
            schema_ready = True
        else:
            try:
                tables = connection.introspection.table_names()
                tables_count = len(tables)
                schema_ready = required_core_tables.issubset(set(tables))
                if schema_ready:
                    _SCHEMA_CHECK_CACHE.update({
                        "verified": True,
                        "tables_count": tables_count,
                        "checked_at": now_mono,
                    })
                else:
                    _SCHEMA_CHECK_CACHE["verified"] = False
            except Exception:
                schema_ready = False
                _SCHEMA_CHECK_CACHE["verified"] = False

    # Report SMTP or HTTPS email API configuration readiness without exposing credentials.
    from apps.accounts.email_service import get_email_runtime_status
    smtp_complete = all((
        getattr(settings, "EMAIL_HOST", ""),
        getattr(settings, "EMAIL_PORT", None),
        getattr(settings, "EMAIL_HOST_USER", ""),
        getattr(settings, "EMAIL_HOST_PASSWORD", ""),
        getattr(settings, "DEFAULT_FROM_EMAIL", ""),
    ))
    resend_configured = bool(os.getenv("RESEND_API_KEY", "").strip())
    brevo_configured = bool(os.getenv("BREVO_API_KEY", "").strip())
    sendgrid_configured = bool(os.getenv("SENDGRID_API_KEY", "").strip())
    sender_configured = bool(
        getattr(settings, "DEFAULT_FROM_EMAIL", "")
        or os.getenv("MAIL_DEFAULT_SENDER", "").strip()
        or os.getenv("RESEND_FROM_EMAIL", "").strip()
    )
    http_email_complete = bool(
        (resend_configured or brevo_configured or sendgrid_configured)
        and sender_configured
    )
    email_configuration_complete = smtp_complete or http_email_complete
    if resend_configured and sender_configured:
        email_provider = "resend"
    elif brevo_configured and sender_configured:
        email_provider = "brevo"
    elif sendgrid_configured and sender_configured:
        email_provider = "sendgrid"
    elif smtp_complete:
        email_provider = "smtp"
    else:
        email_provider = "none"

    email_runtime = get_email_runtime_status()
    email_delivery_tested = bool(email_runtime.get("tested", False))
    last_email_status = email_runtime.get("last_status")
    if not email_configuration_complete:
        email_delivery_state = "not_configured"
    elif not email_delivery_tested:
        email_delivery_state = "configured_not_tested"
    elif last_email_status == "delivered":
        email_delivery_state = "delivered"
    elif last_email_status == "provider_accepted":
        email_delivery_state = "provider_accepted"
    else:
        email_delivery_state = "failed"

    # Detect serverless ephemeral SQLite fallback
    is_serverless = bool(os.getenv('VERCEL') or os.getenv('AWS_LAMBDA_FUNCTION_NAME'))
    is_production = (not settings.DEBUG) or os.getenv('DEEPVISION_ENV', '').lower() == 'production'
    db_name = str(connection.settings_dict.get('NAME') or '')
    is_ephemeral_sqlite = (db_vendor == 'sqlite' and (db_name == ':memory:' or not db_name))
    # Render containers have ephemeral filesystems unless persistent storage is
    # explicitly attached. Production must therefore never present SQLite as ready
    # unless ALLOW_SQLITE_FALLBACK or INIT_DB_IF_MISSING is explicitly enabled.
    is_non_persistent_production_db = (
        is_production
        and db_vendor == 'sqlite'
        and not (
            os.getenv('ALLOW_SQLITE_FALLBACK', 'false').lower() in ('true', '1')
            or os.getenv('INIT_DB_IF_MISSING', 'false').lower() in ('true', '1')
        )
    )

    try:
        user_id = request.user.id if getattr(request, 'user', None) and request.user.is_authenticated else None
        engine_health = get_engine_health(user_id=user_id)
    except Exception as e:
        engine_health = {"status": "standby", "note": str(e)}

    # Diagnostic state resolution
    if not db_ok:
        overall_status = "unavailable"
        http_status = 503
        db_state = "disconnected"
        diagnostic = "Database connection failed. Service is unavailable."
    elif is_non_persistent_production_db or (is_serverless and is_ephemeral_sqlite):
        overall_status = "pending_configuration"
        http_status = 503
        db_state = "pending_configuration"
        schema_ready = False
        diagnostic = "Production requires the persistent PostgreSQL/Supabase DATABASE_URL. SQLite is not accepted as a production database."
    elif not schema_ready:
        overall_status = "pending_migration"
        http_status = 503
        db_state = "connected"
        diagnostic = f"Database connected ({db_vendor}), but required tables are missing ({tables_count} tables found). Schema migration required."
    elif not email_configuration_complete:
        overall_status = "degraded"
        http_status = 200
        db_state = "connected"
        diagnostic = "Database connected and schema verified, but SMTP settings are incomplete. Email-based verification, sign-in OTP, and password recovery cannot be delivered."
    elif email_delivery_state in ("failed", "delivery_failed"):
        overall_status = "degraded"
        http_status = 200
        db_state = "connected"
        diagnostic = "Database connected and schema verified, but the most recent outbound email delivery request failed."
    elif engine_health.get("status") != "healthy":
        overall_status = "degraded"
        http_status = 200
        db_state = "connected"
        diagnostic = "Database connected and schema verified. Surveillance engine standby or degraded."
    else:
        overall_status = "healthy"
        http_status = 200
        db_state = "connected"
        diagnostic = "Database connected and schema verified."

    payload = {
        "status": overall_status,
        "readiness": "ready" if overall_status == "healthy" else ("degraded" if overall_status == "degraded" else "unavailable"),
        "django_app": "online",
        "database": db_state,
        "database_backend": db_vendor,
        "schema_ready": schema_ready,
        "tables_count": tables_count,
        "diagnostic": diagnostic,
        "surveillance_engine": engine_health.get("status", "unknown"),
        "email_delivery": email_delivery_state,
        "email_provider": email_provider,
        "email_configuration_complete": email_configuration_complete,
        "email_delivery_tested": email_delivery_tested,
        "checks": {
            "liveness": "online",
            "database": db_state,
            "schema": "ready" if schema_ready else "pending",
            "email": email_delivery_state,
            "surveillance_engine": engine_health.get("status", "unknown"),
        },
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return JsonResponse(payload, status=http_status)


@ensure_csrf_cookie
def react_app_view(request, *args, **kwargs):
    """
    Serves the production built React single-page application (SPA).
    All client-side routing is handled inside React.
    """
    from django.conf import settings
    from django.http import HttpResponse

    dist_index = settings.BASE_DIR / 'static' / 'dist' / 'index.html'
    if dist_index.exists():
        with open(dist_index, 'r', encoding='utf-8') as f:
            response = HttpResponse(f.read(), content_type='text/html')
            response["Content-Security-Policy"] = (
                "default-src 'self'; "
                "script-src 'self'; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' https://fonts.gstatic.com data:; "
                "img-src 'self' data: blob: https: http:; "
                "media-src 'self' blob: https: http:; "
                "connect-src 'self' https: http: ws: wss:; "
                "base-uri 'self'; "
                "form-action 'self'; "
                "frame-ancestors 'none'; "
                "object-src 'none';"
            )
            return response

    # Fallback to templates/pages/dashboard/index.html if dist not yet built
    return dashboard_view(request)


