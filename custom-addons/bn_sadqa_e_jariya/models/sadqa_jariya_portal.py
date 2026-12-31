from markupsafe import Markup
import json
import logging
import re
import secrets
import string

import requests

from odoo import models, fields, api, _
from odoo.exceptions import UserError

from .sadqa_jariya import FORM_KINDS
from odoo.addons.bn_master_setup import portal_http

# a completed inquiry is reopened before the Final Approval
REOPEN_STATES = ('inquiry', 'hod_approve', 'committee_approval')

_logger = logging.getLogger(__name__)

# Sadqa Jaria institutional integration: POST <portal>/rpc/odoo/institutional/<operation>, {"json": ...} envelope
INSTITUTIONAL_RPC = '/rpc/odoo/institutional/'
EXPORT_PAGE_SIZE = 50


# Portal flow: completed -> Send Form (createApplication) -> form_sent -> Portal Sync imports the submitted form
# -> form_filled -> Send for Inquiry (assignOfficer) -> send_for_inquiry -> Portal Sync imports the inquiry -> inquiry
class SadqaJariya(models.Model):
    _inherit = 'sadqa.jariya'

    def _clean_url(self, url):
        # zero-width space, BOM and non-breaking space pasted with the settings
        return url.strip().replace('​', '').replace('﻿', '').replace(' ', '')

    @api.model
    def _portal_configured(self):
        company = self.env.company
        return bool(company.welfare_instituiton_url and company.odoo_auth_institution_key)

    @api.model
    def _portal_base_url(self):
        """Portal server address, also when the setting already ends with /rpc, /rpc/odoo or /rpc/odoo/institutional"""
        base = self._clean_url(self.env.company.welfare_instituiton_url).rstrip('/')
        for suffix in INSTITUTIONAL_RPC.rstrip('/'), '/rpc/odoo', '/rpc':
            if base.endswith(suffix):
                return base[:-len(suffix)]
        return base

    @api.model
    def _portal_call(self, operation, payload):
        """Call an institutional operation, returns its result (the response's 'json')"""
        company = self.env.company
        if not self._portal_configured():
            raise UserError(_("Set the Welfare Institution URL and Odoo Auth Institution Key in the Company settings."))
        url = self._portal_base_url() + INSTITUTIONAL_RPC + operation
        headers = {
            # pasted keys often bring a space / line break / invisible character with them
            'x-odoo-auth-key': self._clean_url(company.odoo_auth_institution_key or ''),
            'Content-Type': 'application/json'
        }
        body = {'json': json.loads(json.dumps(payload, default=str))}
        # payload is not logged, it may hold the donee's password
        _logger.info("Sadqa e Jariya portal call %s", operation)
        try:
            # one kept-alive connection for every page and acknowledgement of a sync
            response = portal_http.session().post(url, headers=headers, json=body, timeout=30)
        except requests.exceptions.RequestException as e:
            raise UserError(_("Portal %s failed: %s") % (operation, e))
        try:
            result = response.json() or {}
        except ValueError:
            result = {}
        if not response.ok:
            # oRPC error: {"json": {"code": "CONFLICT", "status": 409, "message": "..."}};
            # anything else (an HTML 404 page...) is usually a wrong Welfare Institution URL
            error = result.get('json') if isinstance(result.get('json'), dict) else {}
            message = error.get('message') or ' '.join(re.sub(r'<[^>]+>', ' ', response.text or '').split())[:300]
            raise UserError(_("Portal %(operation)s: %(code)s %(message)s\nCalled: %(url)s",
                              operation=operation,
                              code=error.get('code') or response.status_code,
                              message=message,
                              url=url))
        return result.get('json')

    @api.model
    def _portal_export(self, operation):
        """All rows of a pending export (getSubmittedForms / getCompletedInquiries), page by page"""
        rows, cursor, seen = [], None, set()
        while True:
            payload = {'limit': EXPORT_PAGE_SIZE}
            if cursor:
                payload['cursor'] = cursor
            page = self._portal_call(operation, payload) or {}
            rows += page.get('data') or []
            cursor = page.get('nextCursor')
            if not cursor or cursor in seen:
                return rows
            seen.add(cursor)

    def _generate_portal_password(self):
        alphabet = string.ascii_letters + string.digits
        return ''.join(secrets.choice(alphabet) for _ in range(10))

    def _portal_login_email(self, domain):
        """Login made from the donee name and form number, e.g. masjidnoor.ins-2026-0001@<domain>"""
        self.ensure_one()
        name = re.sub(r'[^a-z0-9]', '', (self.donee_id.name or '').lower())[:30] or 'donee'
        number = re.sub(r'[^a-z0-9]+', '-', (self.name or str(self.id)).lower()).strip('-')
        return f"{name}.{number}@{domain.lower()}"

    def _portal_donee(self):
        donee = self.donee_id
        mobile = re.sub(r'\D', '', donee.mobile or '')
        vals = {
            'odooId': donee.id,
            'name': donee.name,
            # 03001234567, the profile keeps 10 digits
            'whatsapp': '0' + mobile if len(mobile) == 10 else mobile,
            'cnic': re.sub(r'\D', '', donee.cnic_no or ''),
        }
        address = ', '.join(part for part in (donee.street, donee.street2, donee.city) if part)
        if address:
            vals['address'] = address
        area = donee.sadqa_area_id or donee.area
        if area:
            vals['area'] = area.name
        return vals

    def _portal_base_info(self):
        """Basic information known in Odoo, locked for the donee and the officer on the portal
        (the portal defaults cnicNumber / contactNumber / whatsappNumber from the donee itself)"""
        donee = self.donee_id
        values = {
            'requestDate': fields.Date.to_string(self.date) if self.date else False,
            # the donee is the institution
            'institutionName': self.institute_name or donee.name,
            'institutionAddress': self.address or ', '.join(part for part in (donee.street, donee.street2, donee.city) if part),
            # the portal would default it to the donee name, i.e. the institution's
            'responsiblePersonName': donee.sadqa_contact_person,
            # account title / number and photos come from the portal submissions, never from Odoo
            'fatherName': donee.father_name,
            'phoneNumber': donee.phone,
            'applicantLocationLink': self.applicant_location_link,
        }
        return {key: value for key, value in values.items() if value}

    def _portal_login_channels(self):
        """In order of preference: WhatsApp once an approved template is set in the Company settings,
        then SMS (when WhatsApp isn't set up or fails to send). A channel switched off in Settings
        (SMS & WhatsApp) is not used. DO NOT reduce this to one channel: a failed WhatsApp then
        leaves the donee without their login."""
        company = self.env.company
        channels = []
        if company.send_whatsapp and company.institution_login_whatsapp_template \
                and company.institution_login_whatsapp_namespace:
            channels.append('WhatsApp')
        if company.send_sms:
            channels.append('SMS')
        return channels

    def _portal_login_channel(self):
        """The first channel tried, None when WhatsApp and SMS are both switched off"""
        channels = self._portal_login_channels()
        return channels[0] if channels else None

    def _portal_login_by_hand(self, title, login, password_text):
        """WhatsApp and SMS are switched off: the officer gives the donee the login
        (shown to the officer only, not kept on the chatter)"""
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': _("WhatsApp and SMS are switched off in Settings: give donee %s this portal login "
                             "in person and ask them to change the password after the first login. "
                             "Email: %s  Password: %s (also on the donee's profile, for the Portal Password group)") % (
                                 self.donee_id.name, login, password_text),
                'type': 'warning',
                'sticky': True,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def _portal_login_sms(self, login, password_text):
        lines = [_("Assalam-o-Alaikum %s,") % self.donee_id.name, _("Your Sadqa e Jariya portal login:")]
        if self.env.company.institution_portal_login_url:
            lines.append(self.env.company.institution_portal_login_url)
        lines += [_("Email: %s") % login, _("Password: %s") % password_text]
        return '\n'.join(lines)

    def _send_portal_login(self, login, password_text):
        """Send the portal login to the donee: WhatsApp, and SMS if WhatsApp fails.
        Returns (the channel that delivered it or None, the errors of the channels that failed)"""
        self.ensure_one()
        company = self.env.company
        errors = []
        for channel in self._portal_login_channels():
            try:
                if channel == 'WhatsApp':
                    self.env['whatsapp.service'].send_text_template(
                        self.donee_id.mobile,
                        company.institution_login_whatsapp_template,
                        company.institution_login_whatsapp_namespace,
                        [self.donee_id.name, company.institution_portal_login_url, login, password_text],
                        language=company.institution_login_whatsapp_language,
                    )
                else:
                    self.env['sms.service'].send_sms(self.donee_id.mobile, self._portal_login_sms(login, password_text))
                return channel, errors
            except Exception as e:
                _logger.warning("Sadqa e Jariya %s: portal login %s failed: %s", self.name, channel, e)
                errors.append(_("%s failed: %s") % (channel, str(e) or e.__class__.__name__))
        return None, errors or [_("WhatsApp and SMS are switched off in Settings")]

    def _portal_login_sent_note(self, channel, errors):
        """'by SMS', or 'by SMS (WhatsApp failed: ...)' when SMS stood in for WhatsApp"""
        note = _("by %s") % channel
        return note + (' (%s)' % '; '.join(errors) if errors else '')

    def action_send_institution_form(self):
        """createApplication: the donee gets the form on the portal, with their login by WhatsApp / SMS.
        From the list, for every selected application (see _send_institution_forms)"""
        if len(self) > 1:
            return self._send_institution_forms()
        self.ensure_one()
        login, password_text = self._send_form_on_portal()
        if not self._portal_login_channel():
            self.message_post(body=_("📨 Form sent on the portal, login %s given to the donee by hand "
                                     "(WhatsApp and SMS are switched off).") % login)
            return self._portal_login_by_hand(_('Send Form'), login, password_text)
        channel, errors = self._send_form_login(login, password_text)
        if not channel:
            return self._show_notification(_('Send Form'), _('Form sent on the portal, but the login could not be sent (%s). '
                                                             'Use Reset Portal Password.') % '; '.join(errors), 'warning')
        sent = self._portal_login_sent_note(channel, errors)
        return self._show_notification(_('Send Form'), _('Form sent, the donee got the portal login %s.') % sent,
                                       'warning' if errors else 'success')

    def _send_form_on_portal(self):
        """Check the application and create it on the portal (form_sent). Returns (the donee's login,
        the password to tell them). Raises UserError before anything is written."""
        self.ensure_one()
        domain = (self.env.company.institution_portal_email_domain or '').strip().lstrip('@')
        if not domain:
            raise UserError(_("Set the Portal Login Email Domain in the Company settings first."))
        if self.state != 'completed':
            raise UserError(_("Only completed applications can be sent the form."))
        if not self.institution_category:
            raise UserError(_("Select the Institution Type first, it decides which form the donee fills."))
        if not self.institution_type:
            raise UserError(_("Select the Institution Type (Masjid / Madrasa) first, it decides the institution section of the form."))
        if self.institution_category not in FORM_KINDS:
            raise UserError(_("Assistance type is selected through Disbursement Items; choose Masjid or Madrasa as the Institution Type."))
        donee = self.donee_id
        donee_vals = self._portal_donee()
        if len(donee_vals['cnic']) != 13:
            raise UserError(_("Donee %s needs a 13-digit CNIC for the portal.") % donee.name)
        if not donee_vals['whatsapp']:
            raise UserError(_("Donee %s has no mobile number.") % donee.name)

        # One permanent login per donee: later applications reuse it, the portal keeps its password
        login = donee.sadqa_portal_login
        new_login = not login
        if new_login:
            login = self._portal_login_email(domain)
        password = self._generate_portal_password()
        payload = {
            'odooId': self.id,
            'donee': donee_vals,
            'credentials': {'email': login, 'password': password},
            'formKind': FORM_KINDS[self.institution_category],
            'institutionType': self.institution_type,
            'baseInfo': self._portal_base_info(),
        }
        if self.subcategory:
            payload['subCategory'] = self.subcategory
        result = self._portal_call('createApplication', payload) or {}

        if new_login:
            donee.sadqa_portal_login = login
            # the portal keeps the password of a new login only; sudo: the field is the Portal Password group's
            donee.sudo().sadqa_portal_password = password
        self.write({
            'state': 'form_sent',
            'portal_application_id': result.get('id') or self.portal_application_id,
            'portal_status': result.get('status'),
        })
        return login, password if new_login else _("Use your existing password")

    def _send_form_login(self, login, password_text):
        """After Send Form: the login to the donee, noted on the chatter; returns (channel or None, errors).
        A failed message is not raised: the application exists on the portal now, it must not be undone"""
        self.ensure_one()
        channel, errors = self._send_portal_login(login, password_text)
        if channel:
            self.message_post(body=_("📨 Form sent on the portal, login %s sent %s to %s.") % (
                login, self._portal_login_sent_note(channel, errors), self.donee_id.mobile))
        else:
            self.message_post(body=_("⚠️ Form sent on the portal (login %s) but the login could not be sent: %s. "
                                     "Use Reset Portal Password to send the donee a login.") % (login, '; '.join(errors)))
        return channel, errors

    def _send_institution_forms(self):
        """Send Form from the list. Only completed applications are sent (where the form shows the button);
        an application the portal refuses, or that misses a field, does not stop the others. Stops at the
        first login that could not be sent, so a WhatsApp / SMS outage does not put every form on the
        portal without telling the donees."""
        title = _('Send Form')
        todo = self.filtered(lambda rec: rec.state == 'completed')
        if not todo:
            raise UserError(_("None of the selected applications is completed: only completed applications can be sent the form."))
        if not self._portal_login_channel():
            raise UserError(_("WhatsApp and SMS are switched off in Settings: send the forms one at a time, "
                              "each shows the login to give the donee by hand."))
        sent, warnings, done = 0, [], self.browse()
        for rec in todo:
            done |= rec
            label = '%s (%s)' % (rec.name, rec.donee_id.name)
            try:
                login, password_text = rec._send_form_on_portal()
            except UserError as e:
                # checked or refused before anything was written: go on with the others
                warnings.append(_("%s: %s") % (label, e.args[0]))
                continue
            channel, errors = rec._send_form_login(login, password_text)
            if not channel:
                warnings.append(_("%s: form sent but the login could not be sent (%s), use Reset Portal Password")
                                % (label, '; '.join(errors)))
                break
            sent += 1
            if errors:
                warnings.append(_("%s: login sent %s") % (label, self._portal_login_sent_note(channel, errors)))
        not_sent = todo - done
        if not_sent:
            warnings.append(_("Stopped, not sent: %s") % ', '.join(not_sent.mapped('name')))
        skipped = len(self) - len(todo)
        lines = [_("Form sent for %s application(s).") % sent]
        if skipped:
            lines.append(_("%s application(s) left out: not completed.") % skipped)
        lines += warnings
        # one line: the notification shows no line breaks
        notification = self._show_notification(title, ' | '.join(lines), 'warning' if warnings else 'success')
        notification['params']['sticky'] = bool(warnings)
        return notification

    def action_reset_portal_password(self):
        """resetDoneePassword: new password on the portal, sent to the donee by WhatsApp / SMS.
        From the list, for every selected application (see _reset_portal_passwords)"""
        if len(self) > 1:
            return self._reset_portal_passwords()
        self.ensure_one()
        donee = self.donee_id
        if not donee.sadqa_portal_login:
            raise UserError(_("Donee %s has no portal login yet, use Send Form.") % donee.name)
        if not self._portal_login_channel():
            password = self._reset_portal_password_on_portal()
            self.message_post(body=_("🔑 Portal password reset, login %s given to the donee by hand "
                                     "(WhatsApp and SMS are switched off).") % donee.sadqa_portal_login)
            return self._portal_login_by_hand(_('Reset Portal Password'), donee.sadqa_portal_login, password)
        channel, errors = self._send_reset_portal_password(self._reset_portal_password_on_portal())
        if not channel:
            return self._show_notification(_('Reset Portal Password'), _(
                "Password changed on the portal, but it could not be sent (%s). It is on the donee's profile "
                "for the Portal Password group, or reset it again.") % '; '.join(errors), 'warning')
        sent = self._portal_login_sent_note(channel, errors)
        return self._show_notification(_('Reset Portal Password'), _('New password sent to the donee %s.') % sent,
                                       'warning' if errors else 'success')

    def _reset_portal_password_on_portal(self):
        """A new password on the portal, kept on the donee (the Portal Password group's field: sudo)"""
        self.ensure_one()
        password = self._generate_portal_password()
        self._portal_call('resetDoneePassword', {'doneeOdooId': self.donee_id.id, 'password': password})
        self.donee_id.sudo().sadqa_portal_password = password
        return password

    def _send_reset_portal_password(self, password):
        """Send the reset password to the donee and note it on the chatter; returns (channel or None, errors).
        A failed message is not raised: that would undo the kept password while the portal already has it"""
        self.ensure_one()
        donee = self.donee_id
        channel, errors = self._send_portal_login(donee.sadqa_portal_login, password)
        if channel:
            self.message_post(body=_("🔑 Portal password reset, login %s sent %s to %s.") % (
                donee.sadqa_portal_login, self._portal_login_sent_note(channel, errors), donee.mobile))
        else:
            self.message_post(body=_("⚠️ Portal password reset (login %s) but it could not be sent: %s. The new password is on "
                                     "the donee's profile for the Portal Password group, or reset it again.") % (
                                         donee.sadqa_portal_login, '; '.join(errors)))
        return channel, errors

    def _reset_portal_passwords(self):
        """Reset Portal Password from the list. Each donee once: its applications share one login.
        Applications without a portal login, or still before Send Form / completed, are left out
        (where the form hides the button). Stops at the first donee the login could not be sent to,
        so a WhatsApp / SMS outage does not change every donee's password without telling them."""
        title = _('Reset Portal Password')
        todo = self.filtered(lambda rec: rec.portal_login and rec.state not in ('draft', 'completed'))
        if not todo:
            raise UserError(_("None of the selected applications has a portal login: use Send Form first."))
        if not self._portal_login_channel():
            raise UserError(_("WhatsApp and SMS are switched off in Settings: reset the applications one at a time, "
                              "each shows the new login to give the donee by hand."))
        applications = self.browse()
        for rec in todo:
            if rec.donee_id not in applications.donee_id:
                applications |= rec
        sent, warnings, done = 0, [], self.browse()
        for rec in applications:
            try:
                password = rec._reset_portal_password_on_portal()
            except UserError as e:
                # the portal refused this donee (nothing changed): go on with the others
                warnings.append(_("%s: %s") % (rec.donee_id.name, e.args[0]))
                done |= rec
                continue
            done |= rec
            channel, errors = rec._send_reset_portal_password(password)
            if not channel:
                warnings.append(_("%s: password changed but not sent (%s), it is on the donee's profile "
                                  "for the Portal Password group") % (rec.donee_id.name, '; '.join(errors)))
                break
            sent += 1
            if errors:
                warnings.append(_("%s: sent %s") % (rec.donee_id.name, self._portal_login_sent_note(channel, errors)))
        not_reset = applications - done
        if not_reset:
            warnings.append(_("Stopped, not reset: %s") % ', '.join(not_reset.donee_id.mapped('name')))
        skipped = len(self) - len(todo)
        lines = [_("New password sent to %s donee(s).") % sent]
        if skipped:
            lines.append(_("%s application(s) left out: no portal login yet, or draft / completed.") % skipped)
        lines += warnings
        # one line: the notification shows no line breaks
        notification = self._show_notification(title, ' | '.join(lines), 'warning' if warnings else 'success')
        notification['params']['sticky'] = bool(warnings)
        return notification

    def _acknowledge(self, operation, field_name, report_id=None):
        """acknowledgeDoneeForm / acknowledgeInquiry (idempotent, the portal keeps the first timestamp);
        an inquiry is acknowledged with its report (required once the inquiry was reopened)"""
        self.ensure_one()
        payload = {'odooId': self.id}
        if report_id:
            payload['reportId'] = report_id
        result = self._portal_call(operation, payload) or {}
        acknowledged_at = self.env['sadqa.jariya.fetch.log']._as_datetime(result.get('acknowledgedAt'))
        self[field_name] = acknowledged_at or fields.Datetime.now()

    def action_send_for_inquiry(self):
        """assignOfficer: the inquiry officer gets the application on the portal"""
        self.ensure_one()
        if self.state != 'form_filled':
            raise UserError(_("The donee has to fill the form before it can be sent for inquiry."))
        if not self.line_ids:
            raise UserError(_("Add the Disbursement Items before sending for inquiry."))
        officer = self.employee_id
        # The portal only assigns an officer once the imported form is acknowledged
        if officer and officer.active and not self.form_acknowledged_at:
            self._acknowledge('acknowledgeDoneeForm', 'form_acknowledged_at')
        result = self._portal_officer_call('assignOfficer', officer)
        self.write({
            'state': 'send_for_inquiry',
            'portal_report_id': result.get('reportId'),
            'portal_status': 'inquiry_assigned',
        })
        self.message_post(body=_("📤 Sent for inquiry to %s on the portal.") % officer.name)
        return self._show_notification(_('Send for Inquiry'), _('Inquiry officer assigned on the portal.'), 'success')

    def _portal_officer_call(self, operation, officer):
        """assignOfficer / reopenInquiry / changeInquiryOfficer for ``officer`` (identified by the Badge ID)"""
        self.ensure_one()
        if not officer:
            raise UserError(_("Select the Inquiry Officer first."))
        if not officer.active:
            raise UserError(_("Inquiry Officer %s is archived. Reactivate the employee before assigning the inquiry.") % officer.name)
        employee_id = (officer.barcode or '').strip()
        try:
            return self._portal_call(operation, {'odooId': self.id, 'employeeId': employee_id}) or {}
        except UserError as error:
            message = str(error).lower()
            if 'bad_request' in message and 'officer' in message and 'employee id' in message:
                hint = _(" The form is already acknowledged; you do not need to resend it.") if operation == 'assignOfficer' else ''
                raise UserError(_(
                    "The portal has no active inquiry officer with employee ID '%(employee_id)s'. "
                    "Add or activate this officer in the portal using the exact Odoo Badge ID, then retry."
                ) % {'employee_id': employee_id} + hint) from error
            raise

    def action_open_officer_wizard(self):
        """Reopen Inquiry / Change Inquiry Officer: pick the officer first"""
        self.ensure_one()
        mode = self.env.context.get('officer_wizard_mode', 'reopen')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Reopen Inquiry') if mode == 'reopen' else _('Change Inquiry Officer'),
            'res_model': 'sadqa.jariya.officer.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_application_id': self.id, 'default_mode': mode,
                        'default_employee_id': self.employee_id.id if mode == 'reopen' else False},
        }

    def action_reopen_inquiry(self, officer):
        """reopenInquiry: a new inquiry report for ``officer``, the application goes back to Send for Inquiry"""
        self.ensure_one()
        if self.state not in REOPEN_STATES:
            raise UserError(_("An inquiry can be reopened once it is completed and before the Final Approval."))
        # the portal reopens only an acknowledged inquiry
        if not self.inquiry_acknowledged_at:
            self._acknowledge('acknowledgeInquiry', 'inquiry_acknowledged_at', self.inquiry_report_ids.sorted('id')[-1:].external_id)
        result = self._portal_officer_call('reopenInquiry', officer)
        self._reset_decisions_for_new_inquiry()
        self.write({
            'state': 'send_for_inquiry',
            'employee_id': officer.id,
            'portal_report_id': result.get('reportId'),
            'portal_status': 'inquiry_assigned',
            'inquiry_acknowledged_at': False,
        })
        self.message_post(body=_("🔁 Inquiry reopened on the portal for %s.") % officer.name)
        return self._show_notification(_('Reopen Inquiry'), _('Inquiry reopened, %s can complete a new report.') % officer.name, 'success')

    def _reset_decisions_for_new_inquiry(self):
        """A reopened inquiry is decided again on its new report: the HOD / Committee remarks and the
        members' decisions of the previous one are kept in the chatter, then cleared."""
        self.ensure_one()
        decided = self.committee_line_ids.filtered(lambda l: l.is_approved or l.is_rejected or l.remarks)
        previous = [(_('HOD Remarks'), self.hod_remarks), (_('Committee Remarks'), self.committee_remarks)]
        previous += [(line.member_id.name, '%s - %s' % (_('Approved') if line.is_approved else _('Rejected') if line.is_rejected else '-',
                                                        line.remarks or '')) for line in decided]
        previous = [(label, value) for label, value in previous if value]
        if previous:
            self.message_post(body=Markup('%s<ul>%s</ul>') % (
                _('Decisions on the previous inquiry (cleared for the new one):'),
                Markup().join(Markup('<li>%s: %s</li>') % (label, value) for label, value in previous)))
        decided.write({'is_approved': False, 'is_rejected': False, 'remarks': False})
        self.write({'hod_remarks': False, 'committee_remarks': False})

    def action_change_inquiry_officer(self, officer):
        """changeInquiryOfficer: the open inquiry (same report) goes to ``officer``"""
        self.ensure_one()
        if self.state != 'send_for_inquiry':
            raise UserError(_("The officer can only be changed while the inquiry is open (Send for Inquiry)."))
        previous = self.employee_id
        result = self._portal_officer_call('changeInquiryOfficer', officer)
        self.write({'employee_id': officer.id, 'portal_report_id': result.get('reportId') or self.portal_report_id})
        self.message_post(body=_("👤 Inquiry officer changed on the portal: %s → %s.") % (previous.name or '-', officer.name))
        return self._show_notification(_('Change Inquiry Officer'), _('%s can now complete the inquiry.') % officer.name, 'success')

    @api.model
    def _sync_portal(self, from_cron=False):
        """Import the submitted forms and completed inquiries waiting on the portal, then acknowledge them"""
        Log = self.env['sadqa.jariya.fetch.log']
        if from_cron and not self._portal_configured():
            return Log
        stages = [
            # export, ACK, ACK field, import
            ('getSubmittedForms', 'acknowledgeDoneeForm', 'form_acknowledged_at', Log._import_form_row),
            ('getCompletedInquiries', 'acknowledgeInquiry', 'inquiry_acknowledged_at', Log._import_inquiry_row),
        ]
        counts, errors, applications, to_acknowledge = [0, 0], [], self.browse(), []
        for index, (export, ack, ack_field, import_row) in enumerate(stages):
            for row in self._portal_export(export):
                try:
                    application = self.browse(int(row.get('odooId') or 0)).exists()
                except (TypeError, ValueError):
                    application = self.browse()
                if not application:
                    errors.append(_("%s: no application with Odoo ID %s") % (export, row.get('odooId')))
                    continue
                try:
                    with self.env.cr.savepoint():
                        if import_row(application, row):
                            counts[index] += 1
                except Exception as e:
                    _logger.exception("Sadqa e Jariya %s: %s import failed", application.name, export)
                    errors.append(f"[{application.name}] {export}: {e}")
                    continue
                applications |= application
                # inquiries are acknowledged with their report
                to_acknowledge.append((application, ack, ack_field, (row.get('inquiry') or {}).get('id') if index else None))

        # Imports are saved before the portal is told: an acknowledged row leaves its export
        if not self.env.context.get('sadqa_jariya_no_commit'):
            self.env.cr.commit()
        for application, ack, ack_field, report_id in to_acknowledge:
            try:
                with self.env.cr.savepoint():
                    application._acknowledge(ack, ack_field, report_id)
            except Exception as e:
                # still exported, acknowledged on the next sync
                errors.append(f"[{application.name}] {ack}: {e}")

        return Log.create({
            'forms_imported': counts[0],
            'inquiries_imported': counts[1],
            'record_ids': [(6, 0, applications.ids)],
            'errors': '\n'.join(errors) or False,
            'sync': not errors,
        })

    def action_check_portal_status(self):
        """Portal Sync, then tell what changed for this application"""
        self.ensure_one()
        state = self.state
        log = self._sync_portal()
        if self.state != state:
            message = _('Form imported, you can now Send for Inquiry.') if self.state == 'form_filled' \
                else _('Inquiry imported, moved to Inquiry Officer.')
            return self._show_notification(_('Check Portal Status'), message, 'success')
        mine = [line for line in (log.errors or '').splitlines() if f"[{self.name}]" in line]
        if mine:
            return self._show_notification(_('Check Portal Status'), '\n'.join(mine), 'danger')
        message = _('The donee has not submitted the form yet.') if state == 'form_sent' \
            else _('The inquiry officer has not completed the inquiry yet.')
        return self._show_notification(_('Check Portal Status'), message, 'warning')
