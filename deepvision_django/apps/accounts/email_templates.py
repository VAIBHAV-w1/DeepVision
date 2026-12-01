"""
DeepVision Email Design System & Category-Specific Templates.

Produces responsive, table-based, inline-CSS HTML emails with matching
structured plain-text fallbacks across every notification category the
backend generates, with zero JavaScript and zero broken external image assets.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone as dt_timezone
from html import escape
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_PUBLIC_APP_URL = "https://vsw-deepvision.vercel.app"
_IST_TZ = dt_timezone(timedelta(hours=5, minutes=30), name="IST")


def get_public_app_url() -> str:
    """Returns canonical HTTPS base URL for dashboard CTAs without exposing internal hosts."""
    raw = (
        os.getenv("DEEPVISION_PUBLIC_APP_URL")
        or os.getenv("PUBLIC_FRONTEND_URL")
        or os.getenv("FRONTEND_URL")
        or DEFAULT_PUBLIC_APP_URL
    ).strip()
    if not raw.startswith(("https://", "http://")):
        return DEFAULT_PUBLIC_APP_URL
    return raw.rstrip("/")


def format_timestamp_with_tz(dt_val: Any) -> str:
    """Formats a datetime cleanly with explicit IST and UTC timezone labels."""
    if dt_val is None or dt_val == "":
        return ""
    parsed = dt_val
    if isinstance(dt_val, (int, float)):
        parsed = datetime.fromtimestamp(float(dt_val), tz=dt_timezone.utc)
    elif isinstance(dt_val, str):
        try:
            parsed = datetime.fromisoformat(dt_val.replace("Z", "+00:00"))
        except Exception:
            return str(dt_val)
    if not isinstance(parsed, datetime):
        return str(dt_val)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    utc_dt = parsed.astimezone(dt_timezone.utc)
    ist_dt = parsed.astimezone(_IST_TZ)
    return f"{ist_dt.strftime('%d %b %Y, %I:%M:%S %p IST')} ({utc_dt.strftime('%H:%M:%S UTC')})"


def _severity_palette(severity: str, category_key: str = "") -> Dict[str, str]:
    sev = (severity or "").strip().lower()
    cat = (category_key or "").strip().lower()

    if cat == "camera_online":
        return {
            "accent": "#059669",
            "accent_soft": "#ECFDF5",
            "accent_border": "#A7F3D0",
            "badge_bg": "#065F46",
            "badge_text": "#ECFDF5",
            "cta_bg": "#059669",
        }
    if cat == "restricted_area_exit":
        return {
            "accent": "#0284C7",
            "accent_soft": "#F0F9FF",
            "accent_border": "#BAE6FD",
            "badge_bg": "#0369A1",
            "badge_text": "#F0F9FF",
            "cta_bg": "#0F172A",
        }
    if cat in ("incident_status_change", "test_email", "admin_notification"):
        if sev == "critical":
            pass
        elif cat == "incident_status_change":
            return {
                "accent": "#0891B2",
                "accent_soft": "#ECFEFF",
                "accent_border": "#A5F3FC",
                "badge_bg": "#0E7490",
                "badge_text": "#ECFEFF",
                "cta_bg": "#0891B2",
            }
        else:
            return {
                "accent": "#0891B2",
                "accent_soft": "#F0F9FF",
                "accent_border": "#BAE6FD",
                "badge_bg": "#0F172A",
                "badge_text": "#38BDF8",
                "cta_bg": "#0891B2",
            }
    if sev == "critical" or cat in ("intrusion", "password_reset"):
        return {
            "accent": "#DC2626",
            "accent_soft": "#FEF2F2",
            "accent_border": "#FECACA",
            "badge_bg": "#991B1B",
            "badge_text": "#FEF2F2",
            "cta_bg": "#B91C1C",
        }
    if sev == "high" or cat in ("restricted_area_entry", "camera_offline", "abandoned_object", "rapid_movement"):
        return {
            "accent": "#D97706",
            "accent_soft": "#FFFBEB",
            "accent_border": "#FDE68A",
            "badge_bg": "#92400E",
            "badge_text": "#FFFBEB",
            "cta_bg": "#0F172A",
        }
    if sev == "medium" or cat in ("loitering", "unusual_movement", "crowding", "clip_scene_match"):
        return {
            "accent": "#2563EB",
            "accent_soft": "#EFF6FF",
            "accent_border": "#BFDBFE",
            "badge_bg": "#1E40AF",
            "badge_text": "#EFF6FF",
            "cta_bg": "#1D4ED8",
        }
    return {
        "accent": "#0891B2",
        "accent_soft": "#F8FAFC",
        "accent_border": "#CBD5E1",
        "badge_bg": "#1E293B",
        "badge_text": "#F1F5F9",
        "cta_bg": "#0F172A",
    }


def _render_email_shell(
    *,
    category_label: str,
    severity_label: str,
    title: str,
    intro: str,
    palette: Dict[str, str],
    rows: List[Tuple[str, str]],
    message_text: str = "",
    recommended_action: str = "",
    otp_code: Optional[str] = None,
    cta_label: Optional[str] = None,
    cta_url: Optional[str] = None,
    secondary_label: Optional[str] = None,
    secondary_url: Optional[str] = None,
    footer_note: str = "Automated security notification from DeepVision Surveillance SOC.",
) -> Tuple[str, str]:
    """
    Renders responsive HTML + structured plain-text using table markup and inline CSS.
    All interpolated dynamic values are strictly HTML-escaped.
    """
    safe_cat = escape(category_label)
    safe_sev = escape(severity_label.upper())
    safe_title = escape(title)
    safe_intro = escape(intro)
    safe_footer = escape(footer_note)

    rows_html_parts: List[str] = []
    plain_rows: List[str] = []
    for label, value in rows:
        if value is None or str(value).strip() == "":
            continue
        clean_label = str(label).strip()
        clean_val = str(value).strip()
        plain_rows.append(f"- {clean_label}: {clean_val}")
        rows_html_parts.append(
            f"""
            <tr>
              <td width="34%" valign="top" style="padding:10px 14px;border-bottom:1px solid #E2E8F0;font-size:12px;font-weight:700;letter-spacing:0.04em;text-transform:uppercase;color:#475569;background-color:#F8FAFC;">{escape(clean_label)}</td>
              <td width="66%" valign="top" style="padding:10px 14px;border-bottom:1px solid #E2E8F0;font-size:13px;font-weight:500;color:#0F172A;word-break:break-word;">{escape(clean_val)}</td>
            </tr>
            """
        )

    details_table_html = ""
    if rows_html_parts:
        details_table_html = f"""
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin:18px 0;border:1px solid #E2E8F0;border-radius:8px;border-collapse:separate;overflow:hidden;">
          {''.join(rows_html_parts)}
        </table>
        """

    otp_html = ""
    if otp_code:
        otp_html = f"""
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin:20px 0;">
          <tr>
            <td align="center" style="padding:20px;background-color:#F8FAFC;border:1px dashed {palette['accent']};border-radius:8px;">
              <div style="font-size:11px;font-weight:700;letter-spacing:0.12em;text-transform:uppercase;color:#64748B;margin-bottom:8px;">One-Time Verification Code</div>
              <div style="font-family:'Courier New',Courier,monospace;font-size:32px;font-weight:800;letter-spacing:8px;color:#0F172A;">{escape(str(otp_code))}</div>
              <div style="font-size:12px;color:#64748B;margin-top:8px;">Valid for 15 minutes · Single use only</div>
            </td>
          </tr>
        </table>
        """

    message_html = ""
    if message_text:
        safe_msg = escape(message_text).replace("\n", "<br />")
        message_html = f"""
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin:16px 0;">
          <tr>
            <td style="padding:14px 16px;background-color:#F8FAFC;border-left:4px solid {palette['accent']};border-radius:4px;font-size:13.5px;line-height:1.6;color:#1E293B;">
              <div style="font-size:11px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;color:#64748B;margin-bottom:4px;">Event Summary</div>
              {safe_msg}
            </td>
          </tr>
        </table>
        """

    action_html = ""
    if recommended_action:
        action_html = f"""
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin:16px 0;">
          <tr>
            <td style="padding:12px 16px;background-color:{palette['accent_soft']};border:1px solid {palette['accent_border']};border-radius:6px;font-size:13px;line-height:1.55;color:#1E293B;">
              <strong style="color:{palette['accent']};display:block;margin-bottom:3px;font-size:11px;letter-spacing:0.06em;text-transform:uppercase;">Recommended Action</strong>
              {escape(recommended_action)}
            </td>
          </tr>
        </table>
        """

    cta_html = ""
    if cta_label and cta_url:
        sec_html = ""
        if secondary_label and secondary_url:
            sec_html = f"""
            <td style="padding-left:10px;">
              <a href="{escape(secondary_url, quote=True)}" style="display:inline-block;padding:11px 18px;border:1px solid #CBD5E1;border-radius:6px;background-color:#FFFFFF;color:#0F172A;font-size:13px;font-weight:600;text-decoration:none;">{escape(secondary_label)}</a>
            </td>
            """
        cta_html = f"""
        <table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin:22px 0 8px 0;">
          <tr>
            <td>
              <a href="{escape(cta_url, quote=True)}" style="display:inline-block;padding:12px 22px;border-radius:6px;background-color:{palette['cta_bg']};color:#FFFFFF;font-size:13.5px;font-weight:700;text-decoration:none;letter-spacing:0.01em;">{escape(cta_label)}</a>
            </td>
            {sec_html}
          </tr>
        </table>
        """

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1.0" />
  <title>{safe_title}</title>
</head>
<body style="margin:0;padding:0;background-color:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0F172A;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#F1F5F9;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:620px;background-color:#FFFFFF;border:1px solid #E2E8F0;border-radius:10px;overflow:hidden;">
          <!-- Header -->
          <tr>
            <td style="background-color:#0B1120;padding:18px 24px;border-bottom:3px solid {palette['accent']};">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                <tr>
                  <td valign="middle">
                    <table role="presentation" cellspacing="0" cellpadding="0" border="0">
                      <tr>
                        <td align="center" valign="middle" width="36" height="36" style="width:36px;height:36px;border-radius:8px;background-color:#111D35;border:1.5px solid #00D2FF;color:#00D2FF;font-weight:800;font-size:14px;letter-spacing:0.04em;">DV</td>
                        <td valign="middle" style="padding-left:12px;">
                          <div style="font-size:16px;font-weight:800;color:#F8FAFC;letter-spacing:0.02em;">DeepVision</div>
                          <div style="font-size:10px;font-weight:700;color:#38BDF8;letter-spacing:0.12em;text-transform:uppercase;">AI Surveillance SOC</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td align="right" valign="middle">
                    <span style="display:inline-block;padding:5px 10px;border-radius:4px;background-color:{palette['badge_bg']};color:{palette['badge_text']};font-size:11px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;">{safe_sev}</span>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
          <!-- Body -->
          <tr>
            <td style="padding:24px 26px;">
              <div style="font-size:11px;font-weight:700;letter-spacing:0.1em;text-transform:uppercase;color:{palette['accent']};margin-bottom:6px;">{safe_cat}</div>
              <h1 style="margin:0 0 10px 0;font-size:21px;line-height:1.3;font-weight:800;color:#0F172A;">{safe_title}</h1>
              <p style="margin:0 0 14px 0;font-size:14px;line-height:1.6;color:#334155;">{safe_intro}</p>
              {otp_html}
              {message_html}
              {details_table_html}
              {action_html}
              {cta_html}
            </td>
          </tr>
          <!-- Footer -->
          <tr>
            <td style="padding:16px 26px;background-color:#F8FAFC;border-top:1px solid #E2E8F0;font-size:11.5px;line-height:1.55;color:#64748B;">
              <div>{safe_footer}</div>
              <div style="margin-top:4px;color:#94A3B8;">Do not reply directly to this automated system address. Review alerts inside your authenticated DeepVision workspace.</div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    plain_lines = [
        f"DeepVision AI Surveillance SOC — {category_label} [{severity_label.upper()}]",
        "=" * 64,
        title,
        "",
        intro,
    ]
    if otp_code:
        plain_lines.extend(["", f"Verification Code: {otp_code} (expires in 15 minutes)"])
    if message_text:
        plain_lines.extend(["", f"Details: {message_text}"])
    if plain_rows:
        plain_lines.extend(["", "Event Information:", *plain_rows])
    if recommended_action:
        plain_lines.extend(["", f"Recommended Action: {recommended_action}"])
    if cta_label and cta_url:
        plain_lines.extend(["", f"{cta_label}: {cta_url}"])
    if secondary_label and secondary_url:
        plain_lines.append(f"{secondary_label}: {secondary_url}")
    plain_lines.extend(["", "-" * 64, footer_note])

    return html_body, "\n".join(plain_lines)


def build_auth_otp_email(kind: str, otp: str, full_name: Optional[str] = None) -> Tuple[str, str, str]:
    """Builds customized OTP emails (`otp_verification`, `login_otp`, `password_reset`)."""
    app_url = get_public_app_url()
    greeting_name = f" {full_name.strip()}" if full_name and str(full_name).strip() else ""
    now_str = format_timestamp_with_tz(datetime.now(dt_timezone.utc))

    specs = {
        "otp_verification": {
            "subject": "DeepVision - Email Verification",
            "category": "Account Verification",
            "severity": "Security Notice",
            "title": "Verify Your Email Address",
            "intro": f"Hello{greeting_name}, enter the 6-digit verification code below to activate your DeepVision account.",
            "action": "If you did not create a DeepVision account, ignore this email cleanly.",
        },
        "login_otp": {
            "subject": "DeepVision - Sign-In Verification Code",
            "category": "Multi-Factor Sign-In",
            "severity": "Security Notice",
            "title": "Sign-In Verification Required",
            "intro": f"Hello{greeting_name}, use this single-use verification code to complete your DeepVision sign-in.",
            "action": "If you did not initiate this sign-in attempt, change your password immediately.",
        },
        "password_reset": {
            "subject": "DeepVision - Password Reset Verification",
            "category": "Password Recovery",
            "severity": "Important",
            "title": "Reset Your DeepVision Password",
            "intro": f"Hello{greeting_name}, enter this verification code to authorize resetting your account password.",
            "action": "Never share this recovery code with anyone. If you did not request a reset, your account remains unchanged.",
        },
    }
    spec = specs.get(kind, specs["otp_verification"])
    palette = _severity_palette(spec["severity"], kind)
    rows = [("Issued At", now_str), ("Workspace", app_url)]
    html, text = _render_email_shell(
        category_label=spec["category"],
        severity_label=spec["severity"],
        title=spec["title"],
        intro=spec["intro"],
        palette=palette,
        rows=rows,
        recommended_action=spec["action"],
        otp_code=str(otp),
        cta_label="Open DeepVision",
        cta_url=app_url,
    )
    return spec["subject"], html, text


def build_account_security_email(
    event_kind: str,
    *,
    full_name: Optional[str] = None,
    detail: str = "",
    ip_address: str = "",
    occurred_at: Any = None,
) -> Tuple[str, str, str]:
    """Builds Account Security emails (e.g., password changed, credential recovery completed)."""
    app_url = get_public_app_url()
    greeting_name = f" {full_name.strip()}" if full_name and str(full_name).strip() else ""
    ts_str = format_timestamp_with_tz(occurred_at or datetime.now(dt_timezone.utc))

    if event_kind == "password_changed":
        subject = "DeepVision Account Security — Password Updated"
        title = "Your Account Password Was Changed"
        intro = f"Hello{greeting_name}, your DeepVision account password was successfully updated."
        action = "If you did not make this change, use Forgot Password immediately and notify an administrator."
        sev = "high"
    else:
        subject = "DeepVision Account Security Notification"
        title = "Account Security Activity Notice"
        intro = f"Hello{greeting_name}, security-sensitive activity was recorded on your DeepVision account."
        action = "Review your account settings and active credentials if you do not recognize this action."
        sev = "medium"

    rows = [("Timestamp", ts_str)]
    if ip_address:
        rows.append(("Source IP", str(ip_address)))
    if detail:
        rows.append(("Activity Detail", detail))
    rows.append(("Account Settings", f"{app_url}/#settings"))

    palette = _severity_palette(sev, "account_security")
    html, text = _render_email_shell(
        category_label="Account Security",
        severity_label=sev,
        title=title,
        intro=intro,
        palette=palette,
        rows=rows,
        recommended_action=action,
        cta_label="Review Account Settings",
        cta_url=f"{app_url}/#settings",
    )
    return subject, html, text


def build_admin_notification_email(
    *,
    recipient_name: Optional[str] = None,
    title: str = "DeepVision Administrative Notification",
    message: str = "",
    severity: str = "medium",
    category_label: str = "Administrative Notification",
    subject_prefix: str = "DeepVision",
    extra_rows: Optional[List[Tuple[str, str]]] = None,
) -> Tuple[str, str, str]:
    """Builds administrative and email delivery verification emails."""
    app_url = get_public_app_url()
    greeting = f"Hello {recipient_name.strip()}," if recipient_name and str(recipient_name).strip() else "Hello,"
    ts_str = format_timestamp_with_tz(datetime.now(dt_timezone.utc))
    sev = (severity or "medium").lower()
    palette = _severity_palette(sev, "admin_notification")
    rows: List[Tuple[str, str]] = [("Timestamp", ts_str), ("Workspace", app_url)]
    if extra_rows:
        rows.extend(extra_rows)

    subject = f"{subject_prefix} - {title}" if subject_prefix else title
    html, text = _render_email_shell(
        category_label=category_label,
        severity_label=sev,
        title=title,
        intro=f"{greeting} {message}" if message else greeting,
        palette=palette,
        rows=rows,
        recommended_action="Configure alert severity filters, restricted-zone rules, and notification recipients in Notification Settings.",
        cta_label="Open Settings",
        cta_url=f"{app_url}/#settings",
    )
    return subject, html, text


def build_camera_status_email(
    *,
    event_kind: str,
    camera_id: int,
    camera_name: str,
    camera_location: str,
    reason: str = "",
    occurred_at: Any = None,
) -> Tuple[str, str, str]:
    """Builds customized emails for `camera_offline` and `camera_online` events."""
    app_url = get_public_app_url()
    ts_str = format_timestamp_with_tz(occurred_at or datetime.now(dt_timezone.utc))
    cam_url = f"{app_url}/#cameras?camera={int(camera_id)}"

    if event_kind == "camera_online":
        subject = f"DeepVision Camera Online — {camera_name}"
        sev = "low"
        cat_label = "Camera Connectivity Restored"
        title = f"Camera Reconnected: {camera_name}"
        intro = "Video stream acquisition has resumed and AI surveillance monitoring is active again."
        action = "No manual intervention required unless stream drops again."
        status_val = "Online / Streaming Active"
    else:
        subject = f"DeepVision Camera Offline Alert — {camera_name}"
        sev = "high"
        cat_label = "Camera Offline Alert"
        title = f"Camera Disconnected: {camera_name}"
        intro = "The camera capture worker lost signal and monitoring is currently interrupted."
        action = "Verify camera power, local hardware/network connection, and reconnect from Camera Management."
        status_val = "Unexpectedly Offline"

    rows = [
        ("Camera", f"{camera_name} (#{int(camera_id)})"),
        ("Location", camera_location or "Default Zone"),
        ("Status", status_val),
        ("Detected At", ts_str),
    ]
    if reason:
        rows.append(("Detail", reason))

    palette = _severity_palette(sev, event_kind)
    html, text = _render_email_shell(
        category_label=cat_label,
        severity_label=sev,
        title=title,
        intro=intro,
        palette=palette,
        rows=rows,
        recommended_action=action,
        cta_label="Inspect Camera Health",
        cta_url=cam_url,
    )
    return subject, html, text


def build_incident_status_email(
    *,
    alert_id: int,
    alert_title: str,
    event_type: str,
    severity: str,
    old_status: str,
    new_status: str,
    camera_name: str,
    camera_location: str,
    actor_name: Optional[str] = None,
    updated_at: Any = None,
) -> Tuple[str, str, str]:
    """Builds email notification when a security incident transitions status (e.g. acknowledged / resolved)."""
    app_url = get_public_app_url()
    ts_str = format_timestamp_with_tz(updated_at or datetime.now(dt_timezone.utc))
    incident_url = f"{app_url}/#alerts?incident={int(alert_id)}"
    clean_new = str(new_status or "").strip().lower()
    clean_old = str(old_status or "").strip().lower() or "new"
    readable_new = clean_new.capitalize() or "Updated"

    subject = f"DeepVision Incident #{int(alert_id)} {readable_new} — {alert_title}"
    rows = [
        ("Incident Reference", f"Alert #{int(alert_id)}"),
        ("Event Type", (event_type or "security_event").replace("_", " ").title()),
        ("Status Transition", f"{clean_old.upper()} -> {clean_new.upper()}"),
        ("Severity", (severity or "medium").upper()),
        ("Camera", camera_name),
        ("Location", camera_location or "Monitored Area"),
        ("Updated At", ts_str),
    ]
    if actor_name:
        rows.append(("Updated By", actor_name))

    action = (
        "Incident closed. Review archived evidence or reopen notes inside the Incident Workspace."
        if clean_new == "resolved"
        else "Investigation is underway. Add forensic notes or attach case actions when complete."
    )
    palette = _severity_palette(severity, "incident_status_change")
    html, text = _render_email_shell(
        category_label="Incident Status Update",
        severity_label=severity or "medium",
        title=f"Incident {readable_new}: {alert_title}",
        intro=f"Security Alert #{int(alert_id)} has moved from {clean_old.upper()} to {clean_new.upper()}.",
        palette=palette,
        rows=rows,
        recommended_action=action,
        cta_label="Open Incident Record",
        cta_url=incident_url,
    )
    return subject, html, text


def build_security_alert_email(
    *,
    alert_id: Optional[int],
    event_type: str,
    severity: str,
    title: str,
    message: str,
    camera_name: str,
    camera_location: str,
    camera_id: Optional[int] = None,
    zone_name: Optional[str] = None,
    detected_at: Any = None,
    confidence: Optional[float] = None,
    track_id: Optional[int] = None,
    repeat_count: int = 1,
    object_summary: Optional[str] = None,
    evidence_url: Optional[str] = None,
) -> Tuple[str, str, str]:
    """
    Builds distinct, customized emails for every security event category generated by DeepVision:
      - restricted_area_entry (distinguishes first entry vs repeated detection)
      - restricted_area_exit
      - intrusion (unauthorized access / perimeter intrusion)
      - loitering
      - unusual_movement / rapid_movement
      - abandoned_object
      - crowding
      - unexpected_object
      - clip_scene_match
      - critical incident emphasis whenever severity == 'critical'
    """
    app_url = get_public_app_url()
    ev_key = (event_type or "security_event").strip().lower()
    sev = (severity or "medium").strip().lower()
    ts_str = format_timestamp_with_tz(detected_at or datetime.now(dt_timezone.utc))
    incident_url = f"{app_url}/#alerts?incident={int(alert_id)}" if alert_id else f"{app_url}/#alerts"
    cam_url = f"{app_url}/#cameras?camera={int(camera_id)}" if camera_id else None

    is_repeat_restricted = (ev_key in ("restricted_area_entry", "intrusion") and int(repeat_count or 1) > 1)

    category_specs = {
        "restricted_area_entry": {
            "category": "Restricted-Area Repeated Detection" if is_repeat_restricted else "Restricted-Area Entry Alert",
            "title_prefix": f"Repeated Restricted-Area Entry (#{repeat_count})" if is_repeat_restricted else "Restricted-Area Entry Detected",
            "intro": (
                f"Repeated entry (#{repeat_count} recent events) detected inside a protected restricted perimeter."
                if is_repeat_restricted
                else "An object or person crossed into an active restricted security zone."
            ),
            "action": "Verify live camera feed and inspect the restricted-zone boundary immediately.",
        },
        "restricted_area_exit": {
            "category": "Restricted-Area Exit Event",
            "title_prefix": "Restricted-Area Exit Detected",
            "intro": "A tracked subject exited a monitored restricted perimeter boundary.",
            "action": "Confirm authorized departure or review preceding entry footage in Incidents.",
        },
        "intrusion": {
            "category": "Unauthorized Access / Perimeter Intrusion",
            "title_prefix": "Unauthorized Restricted Perimeter Access",
            "intro": "Unauthorized entry detected inside a protected high-security perimeter.",
            "action": "Treat as potential unauthorized access. Inspect live camera feed and dispatch security if unverified.",
        },
        "loitering": {
            "category": "Loitering Detection",
            "title_prefix": "Prolonged Loitering Detected",
            "intro": "A tracked person remained stationary or within the same monitored region beyond threshold.",
            "action": "Review live camera behavior and verify whether subject presence is authorized.",
        },
        "unusual_movement": {
            "category": "Suspicious Activity — Unusual Movement",
            "title_prefix": "Unusual / Erratic Movement Detected",
            "intro": "Irregular direction reversals or sustained high-speed movement flagged by behavior analysis.",
            "action": "Inspect recent frames and check surrounding camera channels for follow-up movement.",
        },
        "rapid_movement": {
            "category": "Suspicious Activity — Rapid Dash / Sprint",
            "title_prefix": "High-Velocity Rapid Movement Detected",
            "intro": "Rapid high-speed displacement detected across the monitored camera view.",
            "action": "Verify scene immediately to rule out fleeing, chase, or sudden perimeter breach.",
        },
        "abandoned_object": {
            "category": "Abandoned Object Detection",
            "title_prefix": "Unattended / Abandoned Object Detected",
            "intro": "A carried item remained stationary without its associated owner beyond the unattended threshold.",
            "action": "Visually verify the unattended item and initiate safety protocol if left in a sensitive area.",
        },
        "crowding": {
            "category": "Crowd / High-Density Detection",
            "title_prefix": "Unusual Crowd Density Detected",
            "intro": "Active person count met or exceeded the configured crowding threshold.",
            "action": "Monitor crowd flow and verify occupancy limits at this camera location.",
        },
        "unexpected_object": {
            "category": "Critical Object Alert" if sev == "critical" else "Unauthorized Object Detection",
            "title_prefix": "Unauthorized / Hazardous Object Detected",
            "intro": "A restricted or potentially hazardous object class was flagged in the camera view.",
            "action": "Inspect snapshot immediately and verify safety inside the monitored area.",
        },
        "clip_scene_match": {
            "category": "AI Semantic Scene Alert (CLIP)",
            "title_prefix": "Suspicious Scene Match (CLIP)",
            "intro": "Multimodal scene analysis matched a configured security description prompt.",
            "action": "Inspect scene snapshot and correlate with YOLO detection tracks.",
        },
    }

    spec = category_specs.get(
        ev_key,
        {
            "category": "Security Anomaly Alert",
            "title_prefix": title or "Security Event Detected",
            "intro": "DeepVision AI surveillance flagged an operational security event requiring review.",
            "action": "Open the DeepVision Incident Workspace to review snapshot and video evidence.",
        },
    )

    if sev == "critical":
        spec = dict(spec)
        spec["category"] = f"CRITICAL SECURITY INCIDENT · {spec['category']}"
        spec["action"] = f"IMMEDIATE REVIEW REQUIRED: {spec['action']}"

    zone_suffix = f" — {zone_name}" if zone_name else ""
    email_title = title.strip() if title and title.strip() else f"{spec['title_prefix']}{zone_suffix}"
    if ev_key == "restricted_area_entry" and is_repeat_restricted and "repeat" not in email_title.lower():
        email_title = f"Repeated Restricted-Area Entry (#{repeat_count}){zone_suffix}"

    cam_label = f"{camera_name}" + (f" (#{int(camera_id)})" if camera_id else "")
    subject_tag = f"CRITICAL SECURITY INCIDENT" if sev == "critical" else f"{sev.upper()} Security Alert"
    if ev_key == "restricted_area_entry":
        subject_tag = f"CRITICAL Restricted-Area Alert" if sev == "critical" else f"Restricted-Area Entry ({sev.upper()})"
    elif ev_key == "restricted_area_exit":
        subject_tag = f"Restricted-Area Exit"
    elif ev_key == "intrusion":
        subject_tag = f"CRITICAL Unauthorized Access Alert" if sev == "critical" else f"Unauthorized Access Alert"

    subject = f"DeepVision {subject_tag}: {zone_name or camera_name}"

    rows: List[Tuple[str, str]] = []
    if alert_id is not None:
        rows.append(("Event Reference", f"Event #{int(alert_id)}"))
    rows.append(("Event Type", ev_key.replace("_", " ").title()))
    rows.append(("Severity", sev.upper()))
    rows.append(("Camera", cam_label))
    rows.append(("Location", camera_location or "Monitored Area"))
    if zone_name:
        rows.append(("Restricted Zone", zone_name))
    if object_summary or track_id is not None:
        parts = []
        if object_summary:
            parts.append(str(object_summary))
        if track_id is not None and int(track_id) >= 0:
            parts.append(f"Track #{int(track_id)}")
        if confidence is not None:
            parts.append(f"Confidence {float(confidence) * 100:.0f}%")
        if parts:
            rows.append(("Subject / Object", " · ".join(parts)))
    elif confidence is not None:
        rows.append(("Confidence", f"{float(confidence) * 100:.0f}%"))
    if repeat_count and int(repeat_count) > 1:
        rows.append(("Occurrence Count", f"{int(repeat_count)} recent detections"))
    if ts_str:
        rows.append(("Detected At", ts_str))
    if evidence_url:
        full_ev_url = evidence_url if evidence_url.startswith("http") else f"{app_url}{evidence_url}"
        rows.append(("Evidence Link", full_ev_url))

    palette = _severity_palette(sev, ev_key)
    html, text = _render_email_shell(
        category_label=spec["category"],
        severity_label=sev,
        title=email_title,
        intro=spec["intro"],
        palette=palette,
        rows=rows,
        message_text=message,
        recommended_action=spec["action"],
        cta_label="Review Incident & Evidence",
        cta_url=incident_url,
        secondary_label="Open Live Camera" if cam_url else None,
        secondary_url=cam_url,
    )
    return subject, html, text
