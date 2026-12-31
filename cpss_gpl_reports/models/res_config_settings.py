from odoo import models, fields, api


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    gpl_pnme_amount = fields.Float(
        string="Aide PNME (DA)",
        config_parameter='cpss_gpl.pnme_amount',
        default=21000.0,
        help="Montant proposé sur chaque nouvelle installation, modifiable sur sa fiche"
    )

    gpl_pnme_program = fields.Char(
        string="Programme",
        config_parameter='cpss_gpl.pnme_program',
        default='PNME 2024',
        help="Libellé du programme imprimé sur la facture GPL"
    )

    @api.model
    def _get_gpl_pnme_amount(self):
        return float(self.env['ir.config_parameter'].sudo().get_param('cpss_gpl.pnme_amount', 21000.0))

    @api.model
    def _get_gpl_pnme_program(self):
        return self.env['ir.config_parameter'].sudo().get_param('cpss_gpl.pnme_program', 'PNME 2024')
