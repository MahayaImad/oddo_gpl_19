from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError


class GplServiceInstallation(models.Model):
    """Extension du modèle installation pour intégration des rapports"""
    _inherit = 'gpl.service.installation'

    pnme_aid_amount = fields.Float(
        string='Aide PNME (DA)',
        digits=(16, 2),
        default=lambda self: self.env['res.config.settings']._get_gpl_pnme_amount(),
        copy=False,
        help="Aide de l'État déduite sur la facture GPL imprimée. Mettez 0 si le client n'en bénéficie pas."
    )

    @api.constrains('pnme_aid_amount')
    def _check_pnme_aid_amount(self):
        for record in self:
            if record.pnme_aid_amount < 0:
                raise ValidationError(_("L'aide PNME ne peut pas être négative."))

    def action_print_certificate(self):
        """Imprime le certificat de contrôle"""
        self.ensure_one()

        if self.state != 'done':
            raise UserError(_("Le certificat ne peut être imprimé que pour un montage validé et terminé."))

        return self.env.ref('cpss_gpl_reports.action_report_gpl_montage_certificate').report_action(self)

    def action_print_gpl_invoice(self):
        """Imprime la facture de l'installation"""
        self.ensure_one()

        if self.state != 'done':
            raise UserError(_("La facture ne peut être imprimée que pour un montage validé et terminé."))

        return self.env.ref('cpss_gpl_reports.action_report_gpl_invoice').report_action(self)

    def _get_gpl_invoice_data(self):
        """Contenu de la facture GPL imprimée.

        On reprend la facture comptable quand elle existe, sinon les lignes de
        l'installation : les deux documents ne peuvent donc pas se contredire.
        """
        self.ensure_one()
        invoices = self.sudo().sale_order_id.invoice_ids.filtered(
            lambda m: m.move_type == 'out_invoice' and m.state != 'cancel')
        invoice = invoices.filtered(lambda m: m.state == 'posted')[:1] or invoices[:1]
        if invoice:
            lines = [{
                'name': line.name or line.product_id.display_name,
                'quantity': line.quantity,
                'price_unit': line.price_unit * (1 - line.discount / 100),
                'subtotal': line.price_subtotal,
            } for line in invoice.invoice_line_ids.filtered(lambda l: l.display_type == 'product')]
            taxes = [
                {'name': group['group_name'], 'amount': group['tax_amount_currency']}
                for subtotal in (invoice.tax_totals or {}).get('subtotals', [])
                for group in subtotal['tax_groups']
            ]
            untaxed, total = invoice.amount_untaxed, invoice.amount_total
        else:
            lines, tax_amounts, untaxed, total = [], {}, 0.0, 0.0
            currency = self.env.company.currency_id
            for line in self._get_order_lines():
                values = line.product_id.taxes_id.filtered_domain(
                    self.env['account.tax']._check_company_domain(self.env.company)
                ).compute_all(line.price_unit, currency=currency, quantity=line.quantity,
                              product=line.product_id, partner=self.client_id)
                lines.append({
                    'name': line.name,
                    'quantity': line.quantity,
                    'price_unit': line.price_unit,
                    'subtotal': values['total_excluded'],
                })
                for tax in values['taxes']:
                    group_name = self.env['account.tax'].browse(tax['id']).tax_group_id.name
                    tax_amounts[group_name] = tax_amounts.get(group_name, 0.0) + tax['amount']
                untaxed += values['total_excluded']
                total += values['total_included']
            taxes = [{'name': name, 'amount': amount} for name, amount in tax_amounts.items()]

        posted = invoice.state == 'posted'
        aid = min(self.pnme_aid_amount, total)
        return {
            'number': invoice.name if posted else self.name,
            'date': invoice.invoice_date if posted else fields.Date.context_today(self, self.date_start),
            'lines': lines,
            'untaxed': untaxed,
            'taxes': taxes,
            'total': total,
            'aid': aid,
            'due': total - aid,
            'program': self.env['res.config.settings']._get_gpl_pnme_program(),
        }

    @api.model
    def _format_gpl_amount(self, amount):
        """64220.18 -> 64 220.18"""
        return f"{amount:,.2f}".replace(',', '\u00a0')
