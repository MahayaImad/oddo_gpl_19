from odoo import models, fields, _
from odoo.exceptions import UserError


class GplAppointmentCancelWizard(models.TransientModel):
    _name = 'gpl.appointment.cancel.wizard'
    _description = "Annulation d'un rendez-vous GPL"

    appointment_id = fields.Many2one(
        'gpl.appointment', string='Rendez-vous', required=True, readonly=True, ondelete='cascade')
    reason = fields.Text(string="Raison de l'annulation", required=True)

    def action_validate(self):
        self.ensure_one()
        self.appointment_id._apply_cancellation(self.reason)
        return {'type': 'ir.actions.act_window_close'}


class GplAppointmentRescheduleWizard(models.TransientModel):
    _name = 'gpl.appointment.reschedule.wizard'
    _description = "Report d'un rendez-vous GPL"

    appointment_id = fields.Many2one(
        'gpl.appointment', string='Rendez-vous', required=True, readonly=True, ondelete='cascade')
    current_date = fields.Datetime(string='Date actuelle', related='appointment_id.appointment_date')
    new_date = fields.Datetime(string='Nouvelle date', required=True)
    reason = fields.Text(string='Raison')

    def action_validate(self):
        self.ensure_one()
        if self.new_date <= fields.Datetime.now():
            raise UserError(_("La nouvelle date doit être dans le futur."))
        self.appointment_id._apply_reschedule(self.new_date, self.reason)
        return {'type': 'ir.actions.act_window_close'}
