"""Django-backed email delivery for authentication, surveillance alerts, and system notifications."""
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone as dt_timezone

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.utils.html import strip_tags

from apps.accounts.email_templates import (
    build_account_security_email,
    build_admin_notification_email,
    build_auth_otp_email,
    build_camera_status_email,
    build_incident_status_email,
    build_security_alert_email,
)

logger = logging.getLogger(__name__)

# Process-local runtime telemetry for the most recent email delivery attempt (no secrets or PII stored)
_EMAIL_RUNTIME_STATUS = {
    "tested": False,
    "last_status": None,       # "provider_accepted" | "delivered" | "failed" | None
    "last_provider": None,     # "resend" | "brevo" | "sendgrid" | "smtp" | None
    "last_message_id": None,   # Provider message ID (e.g. Resend email id) if returned
    "last_error_code": None,   # HTTP status code or error category string
}
_STATUS_LOCK = threading.Lock()
_NON_RETRYABLE_ERROR_CODES = frozenset({
    "CONFIG_INCOMPLETE",
    "HTTP_400",
    "HTTP_401",
    "HTTP_403",
})


def get_email_runtime_status():
    """Returns a copy of the process-local email delivery runtime telemetry."""
    with _STATUS_LOCK:
        return dict(_EMAIL_RUNTIME_STATUS)


def reset_email_runtime_status():
    """Resets runtime email telemetry (used for deterministic test isolation)."""
    with _STATUS_LOCK:
        _EMAIL_RUNTIME_STATUS["tested"] = False
        _EMAIL_RUNTIME_STATUS["last_status"] = None
        _EMAIL_RUNTIME_STATUS["last_provider"] = None
        _EMAIL_RUNTIME_STATUS["last_message_id"] = None
        _EMAIL_RUNTIME_STATUS["last_error_code"] = None


def _record_delivery_outcome(status_or_accepted, provider: str, error_code=None, message_id=None):
    if isinstance(status_or_accepted, bool):
        status = "provider_accepted" if status_or_accepted else "failed"
    else:
        status = status_or_accepted
    with _STATUS_LOCK:
        _EMAIL_RUNTIME_STATUS["tested"] = True
        _EMAIL_RUNTIME_STATUS["last_status"] = status
        _EMAIL_RUNTIME_STATUS["last_provider"] = provider
        _EMAIL_RUNTIME_STATUS["last_message_id"] = message_id if status in ("provider_accepted", "delivered") else None
        _EMAIL_RUNTIME_STATUS["last_error_code"] = None if status in ("provider_accepted", "delivered") else error_code


def confirm_email_delivered(provider: str = None, message_id: str = None):
    """Records verified delivery evidence (e.g. from provider webhook or verified receipt)."""
    with _STATUS_LOCK:
        _EMAIL_RUNTIME_STATUS["tested"] = True
        _EMAIL_RUNTIME_STATUS["last_status"] = "delivered"
        if provider:
            _EMAIL_RUNTIME_STATUS["last_provider"] = provider
        if message_id:
            _EMAIL_RUNTIME_STATUS["last_message_id"] = message_id
        _EMAIL_RUNTIME_STATUS["last_error_code"] = None


def _send_via_http_api(recipient_email, subject, html_content, text_content=None):
    """
    HTTPS port-443 email delivery fallback for cloud platforms (such as Render free tier)
    that block outbound SMTP ports 25/465/587.
    Supports Resend, Brevo, or SendGrid when configured via environment variables.
    """
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "") or os.getenv("MAIL_DEFAULT_SENDER", "") or "noreply@deepvision.internal"
    text_body = text_content if isinstance(text_content, str) and text_content.strip() else strip_tags(html_content)

    resend_key = os.getenv("RESEND_API_KEY", "").strip()
    if resend_key:
        try:
            payload = json.dumps({
                "from": os.getenv("RESEND_FROM_EMAIL", "").strip() or from_email,
                "to": [recipient_email],
                "subject": subject,
                "html": html_content,
                "text": text_body,
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.resend.com/emails",
                data=payload,
                headers={
                    "Authorization": f"Bearer {resend_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "DeepVision-Mailer/4.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                if 200 <= resp.status < 300:
                    msg_id = None
                    try:
                        raw = resp.read()
                        if isinstance(raw, (bytes, str)) and raw:
                            parsed = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
                            if isinstance(parsed, dict):
                                msg_id = parsed.get("id")
                    except Exception:
                        msg_id = None
                    logger.info("Email request accepted by Resend HTTPS API (type=%s).", subject)
                    _record_delivery_outcome("provider_accepted", "resend", message_id=msg_id)
                    return True
                _record_delivery_outcome("failed", "resend", f"HTTP_{resp.status}")
        except urllib.error.HTTPError as e:
            logger.warning("Resend HTTPS email delivery rejected (status=%s, type=%s).", e.code, subject)
            _record_delivery_outcome("failed", "resend", f"HTTP_{e.code}")
        except Exception:
            logger.warning("Resend HTTPS email delivery failed (type=%s).", subject)
            _record_delivery_outcome("failed", "resend", "NETWORK_ERROR")

    brevo_key = os.getenv("BREVO_API_KEY", "").strip()
    if brevo_key:
        try:
            payload = json.dumps({
                "sender": {"name": "DeepVision", "email": from_email},
                "to": [{"email": recipient_email}],
                "subject": subject,
                "htmlContent": html_content,
                "textContent": text_body,
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.brevo.com/v3/smtp/email",
                data=payload,
                headers={
                    "api-key": brevo_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                if 200 <= resp.status < 300:
                    logger.info("Email request accepted by Brevo HTTPS API (type=%s).", subject)
                    _record_delivery_outcome("provider_accepted", "brevo")
                    return True
                _record_delivery_outcome("failed", "brevo", f"HTTP_{resp.status}")
        except urllib.error.HTTPError as e:
            logger.warning("Brevo HTTPS email delivery rejected (status=%s, type=%s).", e.code, subject)
            _record_delivery_outcome("failed", "brevo", f"HTTP_{e.code}")
        except Exception:
            logger.warning("Brevo HTTPS email delivery failed (type=%s).", subject)
            _record_delivery_outcome("failed", "brevo", "NETWORK_ERROR")

    sendgrid_key = os.getenv("SENDGRID_API_KEY", "").strip()
    if sendgrid_key:
        try:
            payload = json.dumps({
                "personalizations": [{"to": [{"email": recipient_email}]}],
                "from": {"email": from_email, "name": "DeepVision"},
                "subject": subject,
                "content": [
                    {"type": "text/plain", "value": text_body},
                    {"type": "text/html", "value": html_content},
                ],
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.sendgrid.com/v3/mail/send",
                data=payload,
                headers={
                    "Authorization": f"Bearer {sendgrid_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                if 200 <= resp.status < 300:
                    logger.info("Email request accepted by SendGrid HTTPS API (type=%s).", subject)
                    _record_delivery_outcome("provider_accepted", "sendgrid")
                    return True
                _record_delivery_outcome("failed", "sendgrid", f"HTTP_{resp.status}")
        except urllib.error.HTTPError as e:
            logger.warning("SendGrid HTTPS email delivery rejected (status=%s, type=%s).", e.code, subject)
            _record_delivery_outcome("failed", "sendgrid", f"HTTP_{e.code}")
        except Exception:
            logger.warning("SendGrid HTTPS email delivery failed (type=%s).", subject)
            _record_delivery_outcome("failed", "sendgrid", "NETWORK_ERROR")

    return False


def _send_email(recipient_email, subject, html_content, text_content=None):
    """Send through configured HTTPS email API (preferred in cloud containers) or Django's email backend."""
    email_backend = getattr(settings, "EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
    has_http_api = bool(
        os.environ.get("RESEND_API_KEY", "").strip()
        or os.environ.get("BREVO_API_KEY", "").strip()
        or os.environ.get("SENDGRID_API_KEY", "").strip()
    )
    text_body = text_content if isinstance(text_content, str) and text_content.strip() else strip_tags(html_content)

    # Prefer HTTPS API over raw SMTP when running with default SMTP backend and an HTTPS API key is present
    if email_backend == "django.core.mail.backends.smtp.EmailBackend" and has_http_api:
        if _send_via_http_api(recipient_email, subject, html_content, text_content=text_body):
            return True

    if not all((settings.EMAIL_HOST, settings.EMAIL_HOST_USER,
                settings.EMAIL_HOST_PASSWORD, settings.DEFAULT_FROM_EMAIL)):
        if _send_via_http_api(recipient_email, subject, html_content, text_content=text_body):
            return True
        if not has_http_api:
            _record_delivery_outcome("failed", "smtp", "CONFIG_INCOMPLETE")
        logger.warning("Email delivery skipped: SMTP configuration is incomplete.")
        return False

    try:
        connection = get_connection(
            fail_silently=False,
            timeout=getattr(settings, "EMAIL_TIMEOUT", 5),
        )
        message = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient_email],
            connection=connection,
        )
        message.attach_alternative(html_content, "text/html")
        sent_count = message.send(fail_silently=False)
        if sent_count != 1:
            logger.warning("Email backend did not accept the message (type=%s).", subject)
            if _send_via_http_api(recipient_email, subject, html_content, text_content=text_body):
                return True
            _record_delivery_outcome("failed", "smtp", "REJECTED")
            return False
        logger.info("Email request accepted by configured SMTP backend (type=%s).", subject)
        _record_delivery_outcome("provider_accepted", "smtp")
        return True
    except Exception:
        # SMTP exceptions can contain provider details; keep credentials and
        # recipient data out of logs and try HTTPS API fallback before failing.
        if _send_via_http_api(recipient_email, subject, html_content, text_content=text_body):
            return True
        _record_delivery_outcome("failed", "smtp", "SMTP_ERROR")
        logger.warning("Email delivery failed (type=%s).", subject)
        return False


def _invoke_send_email(recipient_email, subject, html_content, text_content=None) -> bool:
    """Preserves compatibility with unit tests that mock 3-arg `_send_email(recipient, subject, html)`."""
    if text_content is not None:
        try:
            return bool(_send_email(recipient_email, subject, html_content, text_content=text_content))
        except TypeError:
            return bool(_send_email(recipient_email, subject, html_content))
    return bool(_send_email(recipient_email, subject, html_content))


def _send_email_tracked(
    recipient_email,
    subject,
    html_content,
    *,
    text_content=None,
    category="security_alert",
    user_id=None,
    camera_id=None,
    alert_id=None,
    severity=None,
    idem_extra=None,
    max_attempts=2,
    async_retries=False,
):
    """
    Sends email with durable delivery audit tracking, idempotency protection,
    and bounded retries on transient SMTP/network errors.
    """
    from apps.notifications.delivery_service import (
        build_idempotency_key,
        create_or_update_delivery_record,
        was_already_delivered,
    )

    if idem_extra is None and alert_id is None:
        idem_extra = f"{subject}:{int(time.time() // 60)}"
    idem_key = build_idempotency_key(category, recipient_email, alert_id=alert_id, extra=idem_extra)
    if alert_id is not None and was_already_delivered(idem_key):
        return True

    delivery_id = create_or_update_delivery_record(
        idempotency_key=idem_key,
        category=category,
        recipient=recipient_email,
        subject=subject,
        status="pending",
        attempts=0,
        max_attempts=max_attempts,
        user_id=user_id,
        camera_id=camera_id,
        alert_id=alert_id,
        severity=severity,
    )

    def _try_once(attempt_num: int) -> bool:
        ok = _invoke_send_email(recipient_email, subject, html_content, text_content=text_content)
        rt = get_email_runtime_status()
        provider = rt.get("last_provider")
        msg_id = rt.get("last_message_id")
        if ok:
            create_or_update_delivery_record(
                delivery_id=delivery_id,
                idempotency_key=idem_key,
                category=category,
                recipient=recipient_email,
                subject=subject,
                status="sent",
                attempts=attempt_num,
                max_attempts=max_attempts,
                provider=provider,
                error_code=None,
                user_id=user_id,
                camera_id=camera_id,
                alert_id=alert_id,
                severity=severity,
                message_id=msg_id,
            )
            return True
        return False

    if _try_once(1):
        return True

    rt = get_email_runtime_status()
    err_code = rt.get("last_error_code")
    provider = rt.get("last_provider")

    if err_code in _NON_RETRYABLE_ERROR_CODES or max_attempts <= 1:
        create_or_update_delivery_record(
            delivery_id=delivery_id,
            idempotency_key=idem_key,
            category=category,
            recipient=recipient_email,
            subject=subject,
            status="failed",
            attempts=1,
            max_attempts=max_attempts,
            provider=provider,
            error_code=err_code or "SEND_FAILED",
            user_id=user_id,
            camera_id=camera_id,
            alert_id=alert_id,
            severity=severity,
        )
        return False

    if async_retries:
        create_or_update_delivery_record(
            delivery_id=delivery_id,
            idempotency_key=idem_key,
            category=category,
            recipient=recipient_email,
            subject=subject,
            status="retry_scheduled",
            attempts=1,
            max_attempts=max_attempts,
            provider=provider,
            error_code=err_code,
            user_id=user_id,
            camera_id=camera_id,
            alert_id=alert_id,
            severity=severity,
        )

        def _bg_retry(attempt_idx: int):
            try:
                if _try_once(attempt_idx):
                    return
                next_rt = get_email_runtime_status()
                next_err = next_rt.get("last_error_code")
                next_prov = next_rt.get("last_provider")
                if attempt_idx < max_attempts and next_err not in _NON_RETRYABLE_ERROR_CODES:
                    create_or_update_delivery_record(
                        delivery_id=delivery_id,
                        idempotency_key=idem_key,
                        category=category,
                        recipient=recipient_email,
                        subject=subject,
                        status="retry_scheduled",
                        attempts=attempt_idx,
                        max_attempts=max_attempts,
                        provider=next_prov,
                        error_code=next_err,
                        user_id=user_id,
                        camera_id=camera_id,
                        alert_id=alert_id,
                        severity=severity,
                    )
                    delay = min(4.0, 0.5 * (2 ** (attempt_idx - 1)))
                    t = threading.Timer(delay, _bg_retry, args=(attempt_idx + 1,))
                    t.daemon = True
                    t.start()
                else:
                    create_or_update_delivery_record(
                        delivery_id=delivery_id,
                        idempotency_key=idem_key,
                        category=category,
                        recipient=recipient_email,
                        subject=subject,
                        status="failed",
                        attempts=attempt_idx,
                        max_attempts=max_attempts,
                        provider=next_prov,
                        error_code=next_err or "MAX_RETRIES_EXCEEDED",
                        user_id=user_id,
                        camera_id=camera_id,
                        alert_id=alert_id,
                        severity=severity,
                    )
            finally:
                try:
                    from django.db import connection
                    connection.close()
                except Exception:
                    pass

        timer = threading.Timer(0.35, _bg_retry, args=(2,))
        timer.daemon = True
        timer.start()
        return False

    # Synchronous bounded fast retry for interactive flows (OTP / test email)
    for attempt_idx in range(2, max_attempts + 1):
        time.sleep(0.25)
        if _try_once(attempt_idx):
            return True
    final_rt = get_email_runtime_status()
    create_or_update_delivery_record(
        delivery_id=delivery_id,
        idempotency_key=idem_key,
        category=category,
        recipient=recipient_email,
        subject=subject,
        status="failed",
        attempts=max_attempts,
        max_attempts=max_attempts,
        provider=final_rt.get("last_provider"),
        error_code=final_rt.get("last_error_code") or "MAX_RETRIES_EXCEEDED",
        user_id=user_id,
        camera_id=camera_id,
        alert_id=alert_id,
        severity=severity,
    )
    return False


def send_verification_email(recipient_email, otp, full_name=None):
    subject, html_body, text_body = build_auth_otp_email("otp_verification", otp, full_name=full_name)
    return _send_email_tracked(
        recipient_email,
        subject,
        html_body,
        text_content=text_body,
        category="otp_verification",
        idem_extra=f"otp_verify:{otp}:{int(time.time() // 30)}",
        max_attempts=2,
        async_retries=False,
    )


def send_password_reset_email(recipient_email, otp, full_name=None):
    subject, html_body, text_body = build_auth_otp_email("password_reset", otp, full_name=full_name)
    return _send_email_tracked(
        recipient_email,
        subject,
        html_body,
        text_content=text_body,
        category="password_reset",
        idem_extra=f"pw_reset:{otp}:{int(time.time() // 30)}",
        max_attempts=2,
        async_retries=False,
    )


def send_login_otp_email(recipient_email, otp, full_name=None):
    subject, html_body, text_body = build_auth_otp_email("login_otp", otp, full_name=full_name)
    return _send_email_tracked(
        recipient_email,
        subject,
        html_body,
        text_content=text_body,
        category="login_otp",
        idem_extra=f"login_otp:{otp}:{int(time.time() // 30)}",
        max_attempts=2,
        async_retries=False,
    )


def send_test_email(recipient_email, full_name=None, user_id=None):
    subject, html_body, text_body = build_admin_notification_email(
        recipient_name=full_name,
        title="Notification Delivery Test",
        message="This confirmation verifies that DeepVision security alerts, restricted-area notices, and authentication emails are operating cleanly.",
        severity="medium",
        category_label="Notification System Check",
        subject_prefix="DeepVision",
        extra_rows=[("Delivery Mode", "HTML + Plain Text"), ("Channel", "Configured Email Backend")],
    )
    return _send_email_tracked(
        recipient_email,
        subject,
        html_body,
        text_content=text_body,
        category="test_email",
        user_id=user_id,
        idem_extra=f"test:{int(time.time() // 10)}:{recipient_email}",
        max_attempts=2,
        async_retries=False,
    )


def send_admin_notification_email(
    recipient_email,
    *,
    title,
    message,
    severity="medium",
    full_name=None,
    user_id=None,
    extra_rows=None,
    async_retries=True,
):
    """Sends customized administrative notification emails with clean template & bounded retries."""
    if not recipient_email:
        return False
    subject, html_body, text_body = build_admin_notification_email(
        recipient_name=full_name,
        title=title,
        message=message,
        severity=severity,
        category_label="Administrative Notification",
        subject_prefix="DeepVision Admin",
        extra_rows=extra_rows,
    )
    return _send_email_tracked(
        recipient_email,
        subject,
        html_body,
        text_content=text_body,
        category="admin_notification",
        user_id=user_id,
        severity=severity,
        idem_extra=f"admin:{title}:{int(time.time() // 60)}",
        max_attempts=3,
        async_retries=async_retries,
    )


def send_account_security_email(user_id, event_kind, detail="", ip_address="", async_dispatch=False):
    """Notifies user on account security changes (e.g., password reset completed)."""
    def _deliver():
        try:
            from apps.accounts.models import User
            user = User.objects.filter(id=user_id, is_active=True).only("email", "full_name").first()
            if not user or not user.email:
                return False
            subject, html_body, text_body = build_account_security_email(
                event_kind,
                full_name=getattr(user, "full_name", None),
                detail=detail,
                ip_address=ip_address,
            )
            return _send_email_tracked(
                user.email,
                subject,
                html_body,
                text_content=text_body,
                category="account_security",
                user_id=user_id,
                severity="high" if event_kind == "password_changed" else "medium",
                idem_extra=f"acct:{event_kind}:{user_id}:{int(time.time() // 60)}",
                max_attempts=2,
                async_retries=True,
            )
        except Exception:
            logger.warning("[ACCOUNT_SECURITY_EMAIL_WARN] user_id=%s", user_id)
            return False
        finally:
            if async_dispatch:
                try:
                    from django.db import connection
                    connection.close()
                except Exception:
                    pass

    if async_dispatch:
        t = threading.Thread(target=_deliver, daemon=True, name=f"AcctSecEmail-{user_id}")
        t.start()
        return True
    return _deliver()


_ALERT_EVENT_COOLDOWN_LOCK = threading.Lock()
_ALERT_REPEAT_WINDOW = {}  # (camera_id, zone_or_event) -> [timestamps]


def _compute_repeat_count(camera_id, event_type: str, zone_name: str, now_ts: float) -> int:
    if not camera_id or event_type not in ("restricted_area_entry", "intrusion"):
        return 1
    key = (int(camera_id), str(zone_name or event_type).strip().lower())
    window_sec = 900.0  # 15 minutes escalation window
    with _ALERT_EVENT_COOLDOWN_LOCK:
        hist = [ts for ts in _ALERT_REPEAT_WINDOW.get(key, ()) if (now_ts - ts) <= window_sec]
        hist.append(now_ts)
        _ALERT_REPEAT_WINDOW[key] = hist[-25:]
        return len(hist)


def send_security_alert_email(
    user_id,
    alert,
    camera_recipients=None,
    force_restricted_recipients=False,
    evidence_url=None,
):
    """
    Emails opted-in security alerts with per-category templates, restricted-area
    distinction (entry / exit / repeated detection / intrusion), deduplication,
    and per-camera recipients.
    """
    from apps.accounts.models import User
    from apps.cameras.surveillance_config import get_camera_surveillance_config, normalize_recipients
    from apps.notifications.models import NotificationPreference

    severity = (getattr(alert, "severity", None) or "").lower()
    event_type = (getattr(alert, "event_type", None) or "").lower()
    if severity not in {"medium", "high", "critical"} and event_type != "restricted_area_exit":
        return False

    cam_id = getattr(alert, "camera_id", None)
    cam_cfg = get_camera_surveillance_config(cam_id) if cam_id else {}
    preferences = NotificationPreference.objects.filter(user_id=user_id).first()

    # Low-severity operational noise never emails unless explicitly opted into notify_low,
    # OR directional restricted_area_exit rule is active under notify_restricted_entry.
    exit_opted_in = (
        event_type == "restricted_area_exit"
        and (
            (preferences is None and cam_cfg.get("entry_direction") in ("exit", "outward"))
            or (
                preferences is not None
                and preferences.enabled
                and getattr(preferences, "notify_restricted_entry", True)
                and (
                    getattr(preferences, "notify_low", False)
                    or cam_cfg.get("entry_direction") in ("exit", "outward")
                    or force_restricted_recipients
                )
            )
        )
    )
    if severity not in {"medium", "high", "critical"}:
        if not (severity == "low" and ((preferences and getattr(preferences, "notify_low", False)) or exit_opted_in)):
            return False

    allowed_severities = {"high", "critical"}
    if preferences and getattr(preferences, "notify_medium", False):
        allowed_severities.add("medium")
    if (preferences and getattr(preferences, "notify_low", False)) or exit_opted_in:
        allowed_severities.add("low")
    if severity not in allowed_severities:
        return False

    user_email_enabled = True
    if preferences:
        if not preferences.enabled or not getattr(preferences, f"notify_{severity}", False):
            if not exit_opted_in:
                user_email_enabled = False
        event_preference = {
            "loitering": "notify_loitering",
            "restricted_area_entry": "notify_restricted_entry",
            "restricted_area_exit": "notify_restricted_entry",
            "intrusion": "notify_restricted_entry",
            "unusual_movement": "notify_unusual_movement",
            "rapid_movement": "notify_unusual_movement",
            "abandoned_object": "notify_abandoned_object",
        }.get(event_type)
        if event_preference and not getattr(preferences, event_preference, False):
            user_email_enabled = False

    configured_cam_recipients = normalize_recipients(
        camera_recipients if camera_recipients is not None else cam_cfg.get("notification_recipients")
    )

    recipients = []
    seen = set()
    if user_email_enabled:
        user = User.objects.filter(id=user_id, is_active=True).only("email").first()
        if user and user.email and user.email.lower() not in seen:
            seen.add(user.email.lower())
            recipients.append(user.email)

    # Include camera-specific recipients if enabled or explicitly configured on restricted-entry camera
    if configured_cam_recipients and (user_email_enabled or force_restricted_recipients or cam_cfg.get("restricted_entry_enabled")):
        for rec in configured_cam_recipients:
            if rec.lower() not in seen:
                seen.add(rec.lower())
                recipients.append(rec)

    if not recipients:
        return False

    cam_obj = getattr(alert, "camera", None)
    cam_name = getattr(cam_obj, "name", None) or (f"Camera #{cam_id}" if cam_id else "System")
    zone_name = None
    raw_loc = getattr(alert, "location", None)
    if event_type in ("restricted_area_entry", "restricted_area_exit", "intrusion") and raw_loc:
        zone_name = str(raw_loc)
    cam_location = getattr(cam_obj, "location", None) or raw_loc or "Monitored Area"

    alert_id = getattr(alert, "id", None)
    resolved_evidence_url = evidence_url
    if not resolved_evidence_url and alert_id is not None:
        try:
            from apps.evidence.models import Evidence
            ev_id = (
                Evidence.objects.filter(alert_id=alert_id, evidence_type="snapshot")
                .values_list("id", flat=True)
                .first()
            )
            if ev_id:
                resolved_evidence_url = f"/evidence/{int(ev_id)}/preview/"
        except Exception:
            resolved_evidence_url = None

    repeat_count = _compute_repeat_count(cam_id, event_type, zone_name or "", time.time())
    subject, html_body, text_body = build_security_alert_email(
        alert_id=alert_id,
        event_type=event_type,
        severity=severity,
        title=getattr(alert, "title", None) or "",
        message=getattr(alert, "message", None) or "A security event requires review.",
        camera_name=str(cam_name),
        camera_location=str(cam_location),
        camera_id=cam_id,
        zone_name=zone_name,
        detected_at=getattr(alert, "detected_at", None),
        confidence=getattr(alert, "confidence", None),
        track_id=getattr(alert, "track_id", None),
        repeat_count=repeat_count,
        evidence_url=resolved_evidence_url,
    )

    any_sent = False
    for target_email in recipients:
        if _send_email_tracked(
            target_email,
            subject,
            html_body,
            text_content=text_body,
            category=f"security_alert:{event_type or 'general'}" if event_type in ("restricted_area_entry", "restricted_area_exit", "intrusion") else "security_alert",
            user_id=user_id,
            camera_id=cam_id,
            alert_id=alert_id,
            severity=severity,
            max_attempts=3,
            async_retries=True,
        ):
            any_sent = True
    return any_sent


def dispatch_security_alert_email_async(
    user_id,
    alert,
    camera_recipients=None,
    force_restricted_recipients=False,
    evidence_url=None,
):
    """Enqueues security alert email on a background thread in <1ms without stalling inference or evidence capture."""
    def _worker():
        try:
            send_security_alert_email(
                user_id,
                alert,
                camera_recipients=camera_recipients,
                force_restricted_recipients=force_restricted_recipients,
                evidence_url=evidence_url,
            )
        except Exception:
            logger.warning("[ALERT_EMAIL_ASYNC_WARN] alert_id=%s", getattr(alert, "id", None))
        finally:
            try:
                from django.db import connection
                connection.close()
            except Exception:
                pass

    t = threading.Thread(target=_worker, daemon=True, name=f"AlertEmail-{getattr(alert, 'id', 'x')}")
    t.start()
    return True


def _resolve_camera_system_recipients(camera):
    from apps.accounts.models import User
    from apps.cameras.surveillance_config import get_camera_surveillance_config, normalize_recipients
    from apps.notifications.models import NotificationPreference

    preferences = NotificationPreference.objects.filter(user_id=camera.user_id).first()
    user_email_enabled = True
    if preferences and (not preferences.enabled or not getattr(preferences, "notify_system_events", True)):
        user_email_enabled = False

    cam_cfg = get_camera_surveillance_config(camera.id)
    cam_recipients = normalize_recipients(cam_cfg.get("notification_recipients"))

    recipients = []
    seen = set()
    if user_email_enabled:
        owner = User.objects.filter(id=camera.user_id, is_active=True).only("email").first()
        if owner and owner.email and owner.email.lower() not in seen:
            seen.add(owner.email.lower())
            recipients.append(owner.email)
    for rec in cam_recipients:
        if rec.lower() not in seen:
            seen.add(rec.lower())
            recipients.append(rec)
    return recipients


def send_camera_offline_email(camera_id, reason="Camera stream disconnected or unreachable", cooldown_seconds=300):
    """
    Sends deduplicated camera-offline alert emails to the camera owner (if notify_system_events
    and enabled are active) and configured per-camera notification_recipients.
    """
    from apps.cameras.models import Camera

    cam = Camera.objects.filter(id=camera_id, is_active=True).first()
    if not cam:
        return False

    now_ts = time.time()
    cache = getattr(send_camera_offline_email, "_cooldown_cache", None)
    if cache is None:
        cache = {}
        setattr(send_camera_offline_email, "_cooldown_cache", cache)
    last_sent = cache.get(int(camera_id))
    if last_sent is not None and (now_ts - last_sent) < float(cooldown_seconds):
        return False

    recipients = _resolve_camera_system_recipients(cam)
    if not recipients:
        return False

    cache[int(camera_id)] = now_ts
    # Clear online cooldown so a genuine subsequent recovery will always notify
    online_cache = getattr(send_camera_online_email, "_cooldown_cache", None)
    if isinstance(online_cache, dict):
        online_cache.pop(int(camera_id), None)

    subject, html_body, text_body = build_camera_status_email(
        event_kind="camera_offline",
        camera_id=cam.id,
        camera_name=cam.name or f"Camera #{cam.id}",
        camera_location=cam.location or "Default Zone",
        reason=str(reason or "Stream unreachable"),
    )

    any_sent = False
    for target_email in recipients:
        if _send_email_tracked(
            target_email,
            subject,
            html_body,
            text_content=text_body,
            category="camera_offline",
            user_id=cam.user_id,
            camera_id=cam.id,
            severity="high",
            idem_extra=f"cam_offline:{cam.id}:{int(now_ts // max(1, int(cooldown_seconds)))}",
            max_attempts=3,
            async_retries=True,
        ):
            any_sent = True
    return any_sent


def send_camera_online_email(camera_id, reason="Camera stream restored and operational", cooldown_seconds=120):
    """Sends deduplicated camera-online/reconnected notification emails after connectivity recovery."""
    from apps.cameras.models import Camera

    cam = Camera.objects.filter(id=camera_id, is_active=True).first()
    if not cam:
        return False

    now_ts = time.time()
    cache = getattr(send_camera_online_email, "_cooldown_cache", None)
    if cache is None:
        cache = {}
        setattr(send_camera_online_email, "_cooldown_cache", cache)
    last_sent = cache.get(int(camera_id))
    if last_sent is not None and (now_ts - last_sent) < float(cooldown_seconds):
        return False

    recipients = _resolve_camera_system_recipients(cam)
    if not recipients:
        return False

    cache[int(camera_id)] = now_ts
    offline_cache = getattr(send_camera_offline_email, "_cooldown_cache", None)
    if isinstance(offline_cache, dict):
        offline_cache.pop(int(camera_id), None)

    subject, html_body, text_body = build_camera_status_email(
        event_kind="camera_online",
        camera_id=cam.id,
        camera_name=cam.name or f"Camera #{cam.id}",
        camera_location=cam.location or "Default Zone",
        reason=str(reason or "Stream restored"),
    )

    any_sent = False
    for target_email in recipients:
        if _send_email_tracked(
            target_email,
            subject,
            html_body,
            text_content=text_body,
            category="camera_online",
            user_id=cam.user_id,
            camera_id=cam.id,
            severity="low",
            idem_extra=f"cam_online:{cam.id}:{int(now_ts // max(1, int(cooldown_seconds)))}",
            max_attempts=3,
            async_retries=True,
        ):
            any_sent = True
    return any_sent


def send_incident_status_email(
    user_id,
    alert,
    *,
    old_status: str,
    new_status: str,
    actor_name=None,
    async_dispatch=True,
):
    """Notifies user asynchronously when high/critical/restricted incident status changes."""
    sev = (getattr(alert, "severity", None) or "").lower()
    ev_type = (getattr(alert, "event_type", None) or "").lower()
    if sev not in ("high", "critical") and ev_type not in ("restricted_area_entry", "intrusion"):
        return False

    def _deliver():
        try:
            from apps.accounts.models import User
            from apps.notifications.models import NotificationPreference

            preferences = NotificationPreference.objects.filter(user_id=user_id).first()
            if preferences and (not preferences.enabled or not getattr(preferences, "notify_system_events", True)):
                return False
            user = User.objects.filter(id=user_id, is_active=True).only("email").first()
            if not user or not user.email:
                return False

            cam_obj = getattr(alert, "camera", None)
            cam_id = getattr(alert, "camera_id", None)
            cam_name = getattr(cam_obj, "name", None) or (f"Camera #{cam_id}" if cam_id else "System")
            cam_loc = getattr(cam_obj, "location", None) or getattr(alert, "location", None) or "Monitored Area"
            subject, html_body, text_body = build_incident_status_email(
                alert_id=int(getattr(alert, "id", 0)),
                alert_title=getattr(alert, "title", None) or "Security Incident",
                event_type=ev_type,
                severity=sev or "medium",
                old_status=old_status,
                new_status=new_status,
                camera_name=str(cam_name),
                camera_location=str(cam_loc),
                actor_name=actor_name,
            )
            return _send_email_tracked(
                user.email,
                subject,
                html_body,
                text_content=text_body,
                category="incident_status_change",
                user_id=user_id,
                camera_id=cam_id,
                alert_id=getattr(alert, "id", None),
                severity=sev or "medium",
                idem_extra=f"status:{old_status}->{new_status}",
                max_attempts=2,
                async_retries=True,
            )
        except Exception:
            logger.warning("[INCIDENT_STATUS_EMAIL_WARN] alert_id=%s", getattr(alert, "id", None))
            return False
        finally:
            if async_dispatch:
                try:
                    from django.db import connection
                    connection.close()
                except Exception:
                    pass

    if async_dispatch:
        t = threading.Thread(target=_deliver, daemon=True, name=f"IncidentStatusEmail-{getattr(alert, 'id', 'x')}")
        t.start()
        return True
    return _deliver()
