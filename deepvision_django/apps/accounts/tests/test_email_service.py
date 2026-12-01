import json
import os
import urllib.error
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from django.contrib.messages.storage.fallback import FallbackStorage
from django.core import mail
from django.test import RequestFactory, SimpleTestCase, override_settings

from apps.accounts.email_service import (
    confirm_email_delivered,
    get_email_runtime_status,
    reset_email_runtime_status,
    send_login_otp_email,
    send_security_alert_email,
    send_verification_email,
)
from apps.accounts.views import resend_otp_view, resend_reset_otp_view


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_HOST="smtp.example.test",
    EMAIL_PORT=587,
    EMAIL_HOST_USER="operator",
    EMAIL_HOST_PASSWORD="test-only",
    EMAIL_USE_TLS=True,
    EMAIL_USE_SSL=False,
    DEFAULT_FROM_EMAIL="alerts@example.test",
    EMAIL_TIMEOUT=2,
)
class EmailServiceTests(SimpleTestCase):
    def setUp(self):
        mail.outbox = []

    def test_otp_email_uses_django_backend_and_escapes_name(self):
        self.assertTrue(send_verification_email("person@example.test", "012345", "<Operator>"))

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["person@example.test"])
        self.assertIn("012345", message.body)
        html = message.alternatives[0][0]
        self.assertIn("&lt;Operator&gt;", html)
        self.assertNotIn("<Operator>", html)

    @override_settings(EMAIL_HOST_PASSWORD="")
    def test_missing_smtp_credentials_report_delivery_failure(self):
        self.assertFalse(send_verification_email("person@example.test", "012345"))
        self.assertEqual(mail.outbox, [])

    @override_settings(EMAIL_HOST="", EMAIL_HOST_USER="", EMAIL_HOST_PASSWORD="", DEFAULT_FROM_EMAIL="DeepVision <noreply@example.test>")
    def test_resend_https_api_fallback_sends_valid_payload_and_headers(self):
        reset_email_runtime_status()
        fake_resp = MagicMock()
        fake_resp.status = 200
        fake_resp.read.return_value = b'{"id": "re_msg_12345"}'
        fake_resp.__enter__.return_value = fake_resp

        with patch.dict(os.environ, {"RESEND_API_KEY": "re_test_token_do_not_log"}, clear=False):
            with patch("urllib.request.urlopen", return_value=fake_resp) as mock_urlopen:
                ok = send_login_otp_email("operator@example.test", "654321", "SOC Operator")

        self.assertTrue(ok)
        mock_urlopen.assert_called_once()
        req = mock_urlopen.call_args[0][0]
        self.assertEqual(req.full_url, "https://api.resend.com/emails")
        self.assertEqual(req.get_method(), "POST")
        headers_lower = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(headers_lower.get("authorization"), "Bearer re_test_token_do_not_log")
        self.assertEqual(headers_lower.get("content-type"), "application/json")
        payload = json.loads(req.data.decode("utf-8"))
        self.assertEqual(payload["from"], "DeepVision <noreply@example.test>")
        self.assertEqual(payload["to"], ["operator@example.test"])
        self.assertEqual(payload["subject"], "DeepVision - Sign-In Verification Code")
        self.assertIn("654321", payload["html"])
        self.assertIn("654321", payload["text"])
        rt = get_email_runtime_status()
        self.assertTrue(rt["tested"])
        self.assertEqual(rt["last_status"], "provider_accepted")
        self.assertEqual(rt["last_provider"], "resend")
        self.assertEqual(rt["last_message_id"], "re_msg_12345")
        self.assertIsNone(rt["last_error_code"])

        confirm_email_delivered(provider="resend", message_id="re_msg_12345")
        rt_delivered = get_email_runtime_status()
        self.assertEqual(rt_delivered["last_status"], "delivered")

    @override_settings(EMAIL_HOST="", EMAIL_HOST_USER="", EMAIL_HOST_PASSWORD="", DEFAULT_FROM_EMAIL="DeepVision <noreply@example.test>")
    def test_resend_https_api_rejection_reports_failure_without_leaking_key(self):
        http_err = urllib.error.HTTPError(
            url="https://api.resend.com/emails",
            code=403,
            msg="Forbidden",
            hdrs={},
            fp=None,
        )
        with patch.dict(os.environ, {"RESEND_API_KEY": "re_secret_key_value"}, clear=False):
            with patch("urllib.request.urlopen", side_effect=http_err):
                with self.assertLogs("apps.accounts.email_service", level="WARNING") as logs:
                    ok = send_login_otp_email("operator@example.test", "654321", "SOC Operator")

        self.assertFalse(ok)
        joined_logs = " ".join(logs.output)
        self.assertIn("status=403", joined_logs)
        self.assertNotIn("re_secret_key_value", joined_logs)
        self.assertNotIn("654321", joined_logs)
        rt = get_email_runtime_status()
        self.assertTrue(rt["tested"])
        self.assertEqual(rt["last_status"], "failed")
        self.assertEqual(rt["last_provider"], "resend")
        self.assertEqual(rt["last_error_code"], "HTTP_403")


    @patch("apps.accounts.models.User.objects.filter")
    @patch("apps.notifications.models.NotificationPreference.objects.filter")
    def test_high_critical_alert_email_uses_owner_and_alert_context(self, pref_filter, user_filter):
        pref_filter.return_value.first.return_value = None
        user_filter.return_value.only.return_value.first.return_value = SimpleNamespace(
            email="owner@example.test"
        )
        alert = SimpleNamespace(
            id=42,
            severity="critical",
            event_type="intrusion",
            title="Restricted area entry",
            message="Person entered the loading zone.",
            camera_id=4,
        )

        self.assertTrue(send_security_alert_email(7, alert))
        self.assertEqual(mail.outbox[0].to, ["owner@example.test"])
        body = mail.outbox[0].alternatives[0][0]
        self.assertIn("critical", body.lower())
        self.assertIn("Restricted area entry", body)
        self.assertIn("Event #42", body)

    @patch("apps.notifications.models.NotificationPreference.objects.filter")
    def test_low_severity_security_event_is_not_emailed(self, pref_filter):
        alert = SimpleNamespace(severity="low", event_type="loitering")
        self.assertFalse(send_security_alert_email(7, alert))
        pref_filter.assert_not_called()
        self.assertEqual(mail.outbox, [])


class LegacyOtpResendViewTests(SimpleTestCase):
    def _request(self, path, session):
        request = RequestFactory().post(path)
        request.session = session
        request._messages = FallbackStorage(request)
        return request

    def _assert_failure_message(self, request):
        messages = [str(message) for message in request._messages]
        self.assertTrue(any("Failed to send" in message for message in messages))
        self.assertFalse(any("has been sent" in message for message in messages))

    @patch("apps.accounts.views.send_verification_email", side_effect=RuntimeError("credential=secret"))
    @patch("apps.accounts.views.User.objects.filter")
    def test_resend_verification_does_not_claim_delivery_on_backend_failure(self, user_filter, send_email):
        user = Mock(id=12, email="operator@example.test", email_otp_sent_at=None)
        user.generate_otp.return_value = "012345"
        user_filter.return_value.first.return_value = user
        request = self._request("/resend-otp/", {"signup_email": user.email})

        with self.assertLogs("apps.accounts.views", level="WARNING") as logs:
            response = resend_otp_view(request)

        self.assertEqual(response.status_code, 302)
        send_email.assert_called_once_with(user.email, "012345")
        user.save.assert_any_call(update_fields=["email_otp_sent_at"])
        self._assert_failure_message(request)
        self.assertNotIn("credential=secret", " ".join(logs.output))

    @patch("apps.accounts.views.send_password_reset_email", return_value=False)
    @patch("apps.accounts.views.User.objects.filter")
    def test_resend_reset_does_not_claim_delivery_on_backend_failure(self, user_filter, send_email):
        user = Mock(id=13, email="operator@example.test", password_reset_otp_sent_at=None)
        user.generate_reset_otp.return_value = "543210"
        user_filter.return_value.first.return_value = user
        request = self._request("/resend-reset-otp/", {"reset_email": user.email})

        response = resend_reset_otp_view(request)

        self.assertEqual(response.status_code, 302)
        send_email.assert_called_once_with(user.email, "543210")
        user.save.assert_any_call(update_fields=["password_reset_otp_sent_at"])
        self._assert_failure_message(request)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_HOST="smtp.example.test",
    EMAIL_PORT=587,
    EMAIL_HOST_USER="operator",
    EMAIL_HOST_PASSWORD="test-only",
    EMAIL_USE_TLS=True,
    EMAIL_USE_SSL=False,
    DEFAULT_FROM_EMAIL="alerts@example.test",
    EMAIL_TIMEOUT=2,
)
class EmailRetryAndDeliveryLogTests(SimpleTestCase):
    def setUp(self):
        mail.outbox = []
        from apps.notifications.delivery_service import clear_delivery_log
        clear_delivery_log()

    def test_transient_failure_recovers_on_otp_sync_retry(self):
        from apps.accounts.email_service import send_password_reset_email
        from apps.notifications.delivery_service import get_delivery_records

        calls = {"n": 0}

        def flaky_send(recipient_email, subject, html_content):
            calls["n"] += 1
            if calls["n"] == 1:
                from apps.accounts.email_service import _record_delivery_outcome
                _record_delivery_outcome("failed", "smtp", "SMTP_ERROR")
                return False
            from apps.accounts.email_service import _record_delivery_outcome
            _record_delivery_outcome("provider_accepted", "smtp")
            return True

        with patch("apps.accounts.email_service._send_email", side_effect=flaky_send):
            ok = send_password_reset_email("ops@example.test", "123456", "Ops")

        self.assertTrue(ok)
        self.assertEqual(calls["n"], 2)
        recs = get_delivery_records()["records"]
        self.assertEqual(recs[0]["status"], "sent")
        self.assertEqual(recs[0]["attempts"], 2)

    @patch("apps.accounts.models.User.objects.filter")
    @patch("apps.notifications.models.NotificationPreference.objects.filter")
    def test_security_alert_schedules_async_retry_on_transient_failure(self, pref_filter, user_filter):
        from apps.notifications.delivery_service import get_delivery_records
        import time

        pref_filter.return_value.first.return_value = None
        user_filter.return_value.only.return_value.first.return_value = SimpleNamespace(email="owner@example.test")
        alert = SimpleNamespace(
            id=8801,
            severity="critical",
            event_type="restricted_area_entry",
            title="Restricted entry",
            message="Foot crossed vault boundary.",
            camera_id=1,
            detected_at=None,
            location="Vault",
        )

        attempts = {"count": 0}

        def flaky_alert_send(recipient_email, subject, html_content):
            attempts["count"] += 1
            from apps.accounts.email_service import _record_delivery_outcome
            if attempts["count"] == 1:
                _record_delivery_outcome("failed", "smtp", "SMTP_ERROR")
                return False
            _record_delivery_outcome("provider_accepted", "smtp")
            return True

        with patch("apps.accounts.email_service._send_email", side_effect=flaky_alert_send):
            initial_ok = send_security_alert_email(1, alert)
            self.assertFalse(initial_ok)
            time.sleep(0.8)

        self.assertGreaterEqual(attempts["count"], 2)
        recs = [r for r in get_delivery_records(user_id=1)["records"] if r.get("alert_id") == 8801]
        self.assertTrue(recs and recs[0]["status"] == "sent")

    @patch("apps.cameras.surveillance_config.get_camera_surveillance_config")
    @patch("apps.accounts.models.User.objects.filter")
    @patch("apps.notifications.models.NotificationPreference.objects.filter")
    @patch("apps.cameras.models.Camera.objects.filter")
    def test_camera_offline_email_sends_and_deduplicates_within_cooldown(
        self, cam_filter, pref_filter, user_filter, get_cfg
    ):
        from apps.accounts.email_service import send_camera_offline_email
        from apps.notifications.delivery_service import get_delivery_records

        send_camera_offline_email._cooldown_cache = {}
        cam = SimpleNamespace(id=77, name="Lobby Cam", location="Main Lobby", user_id=1, status="online")
        cam_filter.return_value.first.return_value = cam
        pref_filter.return_value.first.return_value = SimpleNamespace(enabled=True, notify_system_events=True)
        user_filter.return_value.only.return_value.first.return_value = SimpleNamespace(email="owner@example.test")
        get_cfg.return_value = {"notification_recipients": ["sec@example.test"]}

        ok1 = send_camera_offline_email(77, reason="Capture dropped", cooldown_seconds=300)
        ok2 = send_camera_offline_email(77, reason="Capture dropped again", cooldown_seconds=300)

        self.assertTrue(ok1)
        self.assertFalse(ok2)
        self.assertEqual(len(mail.outbox), 2)
        recipients = sorted(addr for msg in mail.outbox for addr in msg.to)
        self.assertEqual(recipients, ["owner@example.test", "sec@example.test"])
        self.assertIn("Lobby Cam", mail.outbox[0].subject)
        recs = [r for r in get_delivery_records(user_id=1)["records"] if r.get("category") == "camera_offline"]
        self.assertGreaterEqual(len(recs), 1)
        self.assertEqual(recs[0]["status"], "sent")

    @patch("apps.cameras.surveillance_config.get_camera_surveillance_config")
    @patch("apps.accounts.models.User.objects.filter")
    @patch("apps.notifications.models.NotificationPreference.objects.filter")
    @patch("apps.cameras.models.Camera.objects.filter")
    def test_camera_offline_email_respects_notify_system_events_disabled(
        self, cam_filter, pref_filter, user_filter, get_cfg
    ):
        from apps.accounts.email_service import send_camera_offline_email

        send_camera_offline_email._cooldown_cache = {}
        cam = SimpleNamespace(id=78, name="Gate Cam", location="Gate", user_id=1, status="online")
        cam_filter.return_value.first.return_value = cam
        pref_filter.return_value.first.return_value = SimpleNamespace(enabled=True, notify_system_events=False)
        user_filter.return_value.only.return_value.first.return_value = SimpleNamespace(email="owner@example.test")
        get_cfg.return_value = {"notification_recipients": []}

        ok = send_camera_offline_email(78, reason="Capture dropped", cooldown_seconds=300)
        self.assertFalse(ok)
        self.assertEqual(mail.outbox, [])


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    EMAIL_HOST="smtp.example.test",
    EMAIL_PORT=587,
    EMAIL_HOST_USER="operator",
    EMAIL_HOST_PASSWORD="test-only",
    EMAIL_USE_TLS=True,
    EMAIL_USE_SSL=False,
    DEFAULT_FROM_EMAIL="alerts@example.test",
    EMAIL_TIMEOUT=2,
)
class ComprehensiveEmailAcceptanceTests(SimpleTestCase):
    def setUp(self):
        mail.outbox = []
        from apps.accounts.email_service import (
            _ALERT_REPEAT_WINDOW,
            reset_email_runtime_status,
            send_camera_offline_email,
            send_camera_online_email,
        )
        from apps.notifications.delivery_service import clear_delivery_log
        _ALERT_REPEAT_WINDOW.clear()
        send_camera_offline_email._cooldown_cache = {}
        send_camera_online_email._cooldown_cache = {}
        reset_email_runtime_status()
        clear_delivery_log()

    @patch("apps.cameras.surveillance_config.get_camera_surveillance_config")
    @patch("apps.accounts.models.User.objects.filter")
    @patch("apps.notifications.models.NotificationPreference.objects.filter")
    def test_every_security_event_category_uses_customized_template(self, pref_filter, user_filter, get_cfg):
        from datetime import datetime, timezone as dt_tz
        from apps.evidence.models import Evidence

        pref_filter.return_value.first.return_value = SimpleNamespace(
            enabled=True,
            notify_critical=True,
            notify_high=True,
            notify_medium=True,
            notify_low=True,
            notify_restricted_entry=True,
            notify_loitering=True,
            notify_unusual_movement=True,
            notify_abandoned_object=True,
            notify_system_events=True,
        )
        user_filter.return_value.only.return_value.first.return_value = SimpleNamespace(
            email="secops@example.test", full_name="SecOps Lead"
        )
        get_cfg.return_value = {"notification_recipients": [], "entry_direction": "enter"}

        cases = [
            ("restricted_area_entry", "high", "Restricted-Area Entry"),
            ("restricted_area_exit", "low", "Restricted-Area Exit"),
            ("intrusion", "critical", "Unauthorized Access"),
            ("loitering", "medium", "Loitering Detection"),
            ("unusual_movement", "medium", "Unusual / Erratic Movement"),
            ("rapid_movement", "high", "Rapid Movement"),
            ("abandoned_object", "high", "Abandoned Object Detection"),
            ("crowding", "medium", "Crowd / High-Density"),
            ("unexpected_object", "critical", "CRITICAL SECURITY INCIDENT"),
            ("clip_scene_match", "high", "AI Semantic Scene Alert"),
        ]

        with patch.object(Evidence.objects, "filter") as ev_filter:
            ev_filter.return_value.values_list.return_value.first.return_value = 991
            for idx, (ev_type, sev, expected_phrase) in enumerate(cases, start=1):
                mail.outbox = []
                cam = SimpleNamespace(id=10 + idx, name=f"Gate Cam <{idx}>", location="Sector B")
                alert = SimpleNamespace(
                    id=9000 + idx,
                    severity=sev,
                    event_type=ev_type,
                    title="",
                    message=f"Simulated {ev_type} event\nLine 2 detail",
                    camera_id=cam.id,
                    camera=cam,
                    location="Vault North",
                    track_id=50 + idx,
                    confidence=0.91,
                    detected_at=datetime(2026, 12, 1, 2, 15, idx, tzinfo=dt_tz.utc),
                )
                ok = send_security_alert_email(1, alert)
                self.assertTrue(ok, f"Expected email send for {ev_type}")
                self.assertEqual(len(mail.outbox), 1)
                msg = mail.outbox[0]
                self.assertEqual(msg.to, ["secops@example.test"])
                html = msg.alternatives[0][0]
                text = msg.body
                self.assertNotIn("<script>", html)
                self.assertIn(expected_phrase, html)
                self.assertIn("IST", html)
                self.assertIn("UTC", html)
                self.assertIn(f"#alerts?incident={9000 + idx}", html)
                self.assertIn("/evidence/991/preview/", html)
                self.assertIn(f"Event #{9000 + idx}", text)
                self.assertIn("Gate Cam", text)
                self.assertIn("Recommended Action", text)

    @patch("apps.cameras.surveillance_config.get_camera_surveillance_config")
    @patch("apps.accounts.models.User.objects.filter")
    @patch("apps.notifications.models.NotificationPreference.objects.filter")
    def test_restricted_area_repeated_detection_and_exit_distinction(self, pref_filter, user_filter, get_cfg):
        from datetime import datetime, timezone as dt_tz
        from apps.evidence.models import Evidence

        pref_filter.return_value.first.return_value = SimpleNamespace(
            enabled=True,
            notify_critical=True,
            notify_high=True,
            notify_medium=False,
            notify_low=False,
            notify_restricted_entry=True,
            notify_loitering=True,
            notify_unusual_movement=True,
            notify_abandoned_object=True,
            notify_system_events=True,
        )
        user_filter.return_value.only.return_value.first.return_value = SimpleNamespace(email="owner@example.test")
        get_cfg.return_value = {
            "notification_recipients": ["guard@example.test"],
            "entry_direction": "exit",
            "restricted_entry_enabled": True,
        }

        with patch.object(Evidence.objects, "filter") as ev_filter:
            ev_filter.return_value.values_list.return_value.first.return_value = None
            a1 = SimpleNamespace(
                id=9101, severity="high", event_type="restricted_area_entry",
                title="", message="Entered Zone A", camera_id=5, camera=SimpleNamespace(id=5, name="Dock", location="Bay 1"),
                location="Server Room", track_id=12, confidence=0.88,
                detected_at=datetime(2026, 12, 1, 3, 0, 0, tzinfo=dt_tz.utc),
            )
            a2 = SimpleNamespace(
                id=9102, severity="high", event_type="restricted_area_entry",
                title="", message="Entered Zone A again", camera_id=5, camera=SimpleNamespace(id=5, name="Dock", location="Bay 1"),
                location="Server Room", track_id=13, confidence=0.92,
                detected_at=datetime(2026, 12, 1, 3, 1, 0, tzinfo=dt_tz.utc),
            )
            a3 = SimpleNamespace(
                id=9103, severity="low", event_type="restricted_area_exit",
                title="", message="Exited Zone A", camera_id=5, camera=SimpleNamespace(id=5, name="Dock", location="Bay 1"),
                location="Server Room", track_id=12, confidence=0.86,
                detected_at=datetime(2026, 12, 1, 3, 2, 0, tzinfo=dt_tz.utc),
            )

            self.assertTrue(send_security_alert_email(7, a1))
            self.assertIn("Restricted-Area Entry", mail.outbox[0].alternatives[0][0])

            mail.outbox = []
            self.assertTrue(send_security_alert_email(7, a2))
            self.assertIn("Repeated Restricted-Area Entry", mail.outbox[0].alternatives[0][0])
            self.assertIn("2 recent detections", mail.outbox[0].alternatives[0][0])

            # Duplicate replay of exact alert ID must be suppressed by idempotency
            mail.outbox = []
            self.assertTrue(send_security_alert_email(7, a2))
            self.assertEqual(len(mail.outbox), 0)

            # Restricted-area exit under directional 'exit' rule succeeds cleanly
            mail.outbox = []
            self.assertTrue(send_security_alert_email(7, a3))
            self.assertIn("Restricted-Area Exit", mail.outbox[0].alternatives[0][0])

    @patch("apps.cameras.surveillance_config.get_camera_surveillance_config")
    @patch("apps.accounts.models.User.objects.filter")
    @patch("apps.notifications.models.NotificationPreference.objects.filter")
    @patch("apps.cameras.models.Camera.objects.filter")
    def test_camera_offline_online_and_status_account_admin_emails(
        self, cam_filter, pref_filter, user_filter, get_cfg
    ):
        from apps.accounts.email_service import (
            send_account_security_email,
            send_admin_notification_email,
            send_camera_offline_email,
            send_camera_online_email,
            send_incident_status_email,
        )

        cam = SimpleNamespace(id=88, name="Main Gate", location="Entrance", user_id=2, status="online")
        cam_filter.return_value.first.return_value = cam
        pref_filter.return_value.first.return_value = SimpleNamespace(enabled=True, notify_system_events=True)
        user_filter.return_value.only.return_value.first.return_value = SimpleNamespace(
            email="admin2@example.test", full_name="Admin Two"
        )
        get_cfg.return_value = {"notification_recipients": []}

        self.assertTrue(send_camera_offline_email(88, reason="RTSP drop", cooldown_seconds=300))
        self.assertIn("Camera Offline Alert", mail.outbox[-1].subject)

        self.assertTrue(send_camera_online_email(88, reason="Stream restored", cooldown_seconds=120))
        self.assertIn("Camera Online", mail.outbox[-1].subject)
        self.assertIn("Reconnected", mail.outbox[-1].alternatives[0][0])

        alert = SimpleNamespace(
            id=401, title="Perimeter Breach", event_type="intrusion",
            severity="critical", camera_id=88, camera=cam, location="Gate Zone",
        )
        self.assertTrue(
            send_incident_status_email(
                2, alert, old_status="new", new_status="acknowledged", actor_name="Admin Two", async_dispatch=False
            )
        )
        self.assertIn("Incident #401 Acknowledged", mail.outbox[-1].subject)

        self.assertTrue(send_account_security_email(2, "password_changed", detail="Reset code verified", async_dispatch=False))
        self.assertIn("Password Updated", mail.outbox[-1].subject)

        self.assertTrue(
            send_admin_notification_email(
                "admin2@example.test",
                title="Scheduled Maintenance",
                message="Database check passed.",
                severity="medium",
                full_name="Admin Two",
                user_id=2,
                async_retries=False,
            )
        )
        self.assertIn("Scheduled Maintenance", mail.outbox[-1].subject)

    def test_async_dispatch_never_blocks_caller_thread(self):
        import time
        from apps.accounts.email_service import dispatch_security_alert_email_async
        from apps.evidence.models import Evidence

        with patch("apps.accounts.email_service.send_security_alert_email") as mock_send:
            def slow_send(*args, **kwargs):
                time.sleep(0.35)
                return True
            mock_send.side_effect = slow_send
            alert = SimpleNamespace(id=777, severity="critical", event_type="intrusion")
            t0 = time.perf_counter()
            ok = dispatch_security_alert_email_async(1, alert)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertTrue(ok)
            self.assertLess(elapsed_ms, 200.0)
            time.sleep(0.45)
            mock_send.assert_called_once()

    @patch("apps.cameras.surveillance_config.get_camera_surveillance_config")
    @patch("apps.accounts.models.User.objects.filter")
    @patch("apps.notifications.models.NotificationPreference.objects.filter")
    def test_cross_user_email_isolation_never_leaks_other_user_address(self, pref_filter, user_filter, get_cfg):
        from datetime import datetime, timezone as dt_tz
        from apps.accounts.email_service import send_security_alert_email
        from apps.evidence.models import Evidence

        mail.outbox = []
        get_cfg.return_value = {"notification_recipients": []}
        pref_filter.return_value.first.return_value = None

        def user_lookup(**kwargs):
            uid = kwargs.get("id")
            if uid == 101:
                return SimpleNamespace(
                    only=lambda *a: SimpleNamespace(
                        first=lambda: SimpleNamespace(email="owner101@example.test", full_name="Owner 101")
                    )
                )
            if uid == 202:
                return SimpleNamespace(
                    only=lambda *a: SimpleNamespace(
                        first=lambda: SimpleNamespace(email="other202@example.test", full_name="Other 202")
                    )
                )
            return SimpleNamespace(only=lambda *a: SimpleNamespace(first=lambda: None))

        user_filter.side_effect = user_lookup
        cam = SimpleNamespace(id=1, name="Vault Cam", location="Vault")
        alert = SimpleNamespace(
            id=9909, title="Intrusion", event_type="intrusion", severity="high",
            location="Vault", camera_id=1, camera=cam, message="Detected in vault",
            track_id=1, confidence=0.95,
            detected_at=datetime(2026, 12, 1, 2, 15, 0, tzinfo=dt_tz.utc),
        )
        with patch.object(Evidence.objects, "filter") as ev_filter:
            ev_filter.return_value.values_list.return_value.first.return_value = None
            ok = send_security_alert_email(101, alert)
        self.assertTrue(ok)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["owner101@example.test"])
        self.assertNotIn("other202@example.test", mail.outbox[0].to)



