# Changelog

## 18.0.2.3.1

* Show the contact's mobile number in the notification form, labelled
  **Celular**.
* Fix sending notifications when the WhatsApp template send tracking is
  created.

## 18.0.2.3.0

* Make event key and source model (and source record) optional on
  notifications, so they can be created manually without a source record.
* Make event key and model optional on notification rules.

## 18.0.2.2.0

* Add yearly recurrence.

## 18.0.2.1.0

* Contact type recipients are now loaded from the selection field of the
  Contacts form (`res.partner.tipo` by default, configurable per rule)
  instead of the contact tags.

## 18.0.2.0.0

* Add notification recurrence (daily, weekly, monthly with interval and
  optional end date).
* Add recipient resolution modes: field on the source record, selected
  contacts (multiple) or contact types (categories).
* Fix installation error caused by the `numbercall` field, which was removed
  from `ir.cron` in Odoo 18.

## 18.0.1.0.1

* Fix installation error caused by the `numbercall` field, which was removed
  from `ir.cron` in Odoo 18.

## 18.0.1.0.0

* Initial module: configurable notification rules, send queue, scheduled
  action, "Notificações" menu under *Discuss → WhatsApp* and public
  `schedule()` API.
