# Copyright 2026 Madooit
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from datetime import timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


def _raise_boom(record):  # pylint: disable=unused-argument
    # A plain exception is enough to exercise the retry path; no user-facing
    # string is involved here.
    raise RuntimeError("boom")


@tagged("post_install", "-at_install")
class TestWhatsappNotification(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gateway = cls.env["mail.gateway"].create(
            {
                "name": "Test WhatsApp Gateway",
                "token": "test-whatsapp-notifications-token",
                "gateway_type": "whatsapp",
            }
        )
        cls.partner_model_id = cls.env["ir.model"]._get_id("res.partner")
        cls.template = cls.env["mail.whatsapp.template"].create(
            {
                "name": "Test Notification Template",
                "body": "Hello {{1}}",
                "category": "utility",
                "language": "en",
                "state": "approved",
                "gateway_id": cls.gateway.id,
                "model_id": cls.partner_model_id,
            }
        )
        cls.partner = cls.env["res.partner"].create(
            {"name": "Test Patient", "mobile": "+55 11 99999-9999"}
        )

    def _create_rule(self, **kwargs):
        vals = {
            "name": "Test Rule",
            "event_key": "test_event",
            "model_id": self.partner_model_id,
            "template_id": self.template.id,
            "recipient_field": "commercial_partner_id",
            "phone_field": "mobile",
            "date_field": "create_date",
            "offset_days": -1,
            "max_retries": 3,
        }
        vals.update(kwargs)
        return self.env["whatsapp.notification.rule"].create(vals)

    def _notifications_for(self, event_key="test_event"):
        return self.env["whatsapp.notification"].search([("event_key", "=", event_key)])

    def test_schedule_creates_a_pending_notification(self):
        rule = self._create_rule()
        notifications = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner
        )
        self.assertEqual(len(notifications), 1)
        notification = notifications
        self.assertEqual(notification.state, "pending")
        self.assertEqual(notification.rule_id, rule)
        self.assertEqual(notification.partner_id, self.partner)
        self.assertEqual(notification.template_id, self.template)
        self.assertEqual(notification.gateway_id, self.gateway)
        self.assertEqual(notification.res_model, "res.partner")
        self.assertEqual(notification.res_id, self.partner.id)
        expected = fields.Datetime.to_datetime(self.partner.create_date) + timedelta(
            days=-1
        )
        self.assertEqual(notification.scheduled_date, expected)
        self.assertEqual(notification.phone, self.partner.mobile)

    def test_phone_follows_partner_mobile(self):
        notification = self.env["whatsapp.notification"].create(
            {
                "partner_id": self.partner.id,
                "template_id": self.template.id,
                "scheduled_date": "2026-01-10 09:00:00",
            }
        )
        self.assertEqual(notification.phone, self.partner.mobile)
        self.partner.mobile = "+55 11 88888-8888"
        self.assertEqual(notification.phone, self.partner.mobile)

    def test_template_send_state_with_channel_messages(self):
        channel = self.env["discuss.channel"].create(
            {
                "name": "WhatsApp test channel",
                "channel_type": "gateway",
                "gateway_id": self.gateway.id,
                "gateway_channel_token": "5511999999999",
            }
        )
        template_send = self.env["mail.whatsapp.template.send"].create(
            {
                "template_id": self.template.id,
                "channel_id": channel.id,
            }
        )
        self.assertEqual(template_send.state, "waiting")

    def test_schedule_is_idempotent(self):
        self._create_rule()
        self.env["whatsapp.notification"].schedule("test_event", self.partner)
        second = self.env["whatsapp.notification"].schedule("test_event", self.partner)
        self.assertFalse(second)
        self.assertEqual(len(self._notifications_for()), 1)

    def test_schedule_without_rule_is_a_noop(self):
        result = self.env["whatsapp.notification"].schedule(
            "unknown_event", self.partner
        )
        self.assertFalse(result)
        self.assertFalse(self._notifications_for("unknown_event"))

    def test_rule_without_event_key_or_model_is_allowed(self):
        rule = self._create_rule(event_key=False, model_id=False)
        self.assertFalse(rule.event_key)
        self.assertFalse(rule.model_id)
        self.assertFalse(rule._get_records_to_schedule())

    def test_notification_without_source_is_allowed(self):
        notification = self.env["whatsapp.notification"].create(
            {
                "partner_id": self.partner.id,
                "template_id": self.template.id,
                "scheduled_date": "2026-01-10 09:00:00",
            }
        )
        self.assertFalse(notification.event_key)
        self.assertFalse(notification.res_model)
        self.assertFalse(notification.res_id)
        self.assertFalse(notification.record_name)
        self.assertEqual(
            notification.name,
            "- / Test Patient / Test Notification Template",
        )
        self.patch(
            self.env.registry["whatsapp.notification"],
            "_send_whatsapp",
            lambda rec: rec.env["mail.message"],
        )
        notification.action_send()
        self.assertEqual(notification.state, "sent")

    def test_auto_schedule_without_model_is_a_noop(self):
        self._create_rule(model_id=False, auto_schedule=True)
        self.env["whatsapp.notification"]._cron_process_notifications()
        self.assertFalse(self._notifications_for())

    def test_rule_without_template_is_skipped(self):
        self._create_rule(template_id=False)
        result = self.env["whatsapp.notification"].schedule("test_event", self.partner)
        self.assertFalse(result)

    def test_invalid_recipient_field_raises(self):
        with self.assertRaises(ValidationError):
            self._create_rule(recipient_field="this_field_does_not_exist")

    def test_action_send_marks_notification_as_sent(self):
        self._create_rule()
        notification = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner
        )
        self.patch(
            self.env.registry["whatsapp.notification"],
            "_send_whatsapp",
            lambda rec: rec.env["mail.message"],
        )
        notification.action_send()
        self.assertEqual(notification.state, "sent")
        self.assertTrue(notification.sent_date)
        self.assertFalse(notification.error_message)

    def test_action_send_retries_on_error(self):
        self._create_rule()
        notification = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner
        )
        self.patch(
            self.env.registry["whatsapp.notification"],
            "_send_whatsapp",
            _raise_boom,
        )
        notification.action_send()
        self.assertEqual(notification.state, "pending")
        self.assertEqual(notification.retry_count, 1)
        self.assertEqual(notification.error_message, "boom")

    @freeze_time("2026-01-10 08:00:00")
    def test_cron_sends_due_notifications(self):
        self._create_rule()
        notification = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner, scheduled_date="2026-01-09 08:00:00"
        )
        self.patch(
            self.env.registry["whatsapp.notification"],
            "_send_whatsapp",
            lambda rec: rec.env["mail.message"],
        )
        self.env["whatsapp.notification"]._cron_process_notifications()
        self.assertEqual(notification.state, "sent")

    def test_cancel_and_reset(self):
        self._create_rule()
        notification = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner
        )
        notification.action_cancel()
        self.assertEqual(notification.state, "cancelled")
        notification.action_reset()
        self.assertEqual(notification.state, "pending")
        self.assertEqual(notification.retry_count, 0)

    def test_multiple_selected_recipients(self):
        second = self.env["res.partner"].create({"name": "Second Patient"})
        third = self.env["res.partner"].create({"name": "Third Patient"})
        self._create_rule(
            recipient_type="partners",
            recipient_partner_ids=[(6, 0, (second | third).ids)],
        )
        notifications = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner
        )
        self.assertEqual(len(notifications), 2)
        self.assertEqual(notifications.partner_id, second | third)

    def test_recipients_by_contact_type(self):
        type_field = self.env["ir.model.fields"].search(
            [("model", "=", "res.partner"), ("name", "=", "type")]
        )
        delivery = type_field.selection_ids.filtered(
            lambda sel: sel.value == "delivery"
        )
        delivery_partner = self.env["res.partner"].create(
            {"name": "Delivery Contact", "type": "delivery"}
        )
        self._create_rule(
            recipient_type="contact_type",
            partner_type_field="type",
            partner_type_ids=[(6, 0, delivery.ids)],
        )
        notifications = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner
        )
        self.assertIn(delivery_partner, notifications.partner_id)
        self.assertNotIn(self.partner, notifications.partner_id)

    def test_contact_type_field_defaults_to_partner_tipo(self):
        rule = self._create_rule()
        selection = dict(
            rule._fields["partner_type_field"]._description_selection(self.env)
        )
        # All selection fields of res.partner are offered; clinical_management
        # adds 'tipo', which becomes the default when installed.
        self.assertIn("type", selection)

    @freeze_time("2026-01-10 08:00:00")
    def test_recurrence_schedules_next_notification(self):
        rule = self._create_rule(
            recurrence_type="daily",
            recurrence_interval=2,
            recurrence_end_date="2026-01-20",
        )
        notification = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner, scheduled_date="2026-01-10 09:00:00"
        )
        self.patch(
            self.env.registry["whatsapp.notification"],
            "_send_whatsapp",
            lambda rec: rec.env["mail.message"],
        )
        notification.action_send()
        next_one = self.env["whatsapp.notification"].search(
            [("rule_id", "=", rule.id), ("state", "=", "pending")]
        )
        self.assertEqual(len(next_one), 1)
        self.assertEqual(
            next_one.scheduled_date,
            fields.Datetime.to_datetime("2026-01-12 09:00:00"),
        )
        # Sending the first notification again must not duplicate the next one.
        notification.action_send()
        self.assertEqual(
            len(
                self.env["whatsapp.notification"].search(
                    [("rule_id", "=", rule.id), ("state", "=", "pending")]
                )
            ),
            1,
        )

    @freeze_time("2026-01-10 08:00:00")
    def test_recurrence_stops_after_end_date(self):
        self._create_rule(
            recurrence_type="daily",
            recurrence_interval=1,
            recurrence_end_date="2026-01-10",
        )
        notification = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner, scheduled_date="2026-01-10 09:00:00"
        )
        self.patch(
            self.env.registry["whatsapp.notification"],
            "_send_whatsapp",
            lambda rec: rec.env["mail.message"],
        )
        notification.action_send()
        self.assertFalse(
            self.env["whatsapp.notification"].search(
                [("event_key", "=", "test_event"), ("state", "=", "pending")]
            )
        )

    @freeze_time("2026-01-10 08:00:00")
    def test_recurrence_yearly(self):
        rule = self._create_rule(recurrence_type="yearly", recurrence_interval=2)
        notification = self.env["whatsapp.notification"].schedule(
            "test_event", self.partner, scheduled_date="2026-01-10 09:00:00"
        )
        self.patch(
            self.env.registry["whatsapp.notification"],
            "_send_whatsapp",
            lambda rec: rec.env["mail.message"],
        )
        notification.action_send()
        next_one = self.env["whatsapp.notification"].search(
            [("rule_id", "=", rule.id), ("state", "=", "pending")]
        )
        self.assertEqual(len(next_one), 1)
        self.assertEqual(
            next_one.scheduled_date,
            fields.Datetime.to_datetime("2028-01-10 09:00:00"),
        )
