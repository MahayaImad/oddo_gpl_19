from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.tools import float_compare, str2bool
import logging

import psycopg2

_logger = logging.getLogger(__name__)


class GplAutoDocumentMixin(models.AbstractModel):
    """Commande, livraison et facture d'une opération GPL.

    Les étapes sont les mêmes dans les deux modes :
    - mode simplifié : elles s'enchaînent toutes seules à la fin de l'opération ;
    - mode pas à pas : l'utilisateur les lance une par une avec les boutons.
    """
    _name = 'gpl.auto.document.mixin'
    _description = 'Automatisation documents GPL'

    # === DOCUMENTS LIÉS ===
    sale_order_id = fields.Many2one(
        'sale.order',
        string='Commande de vente',
        readonly=True,
        copy=False,
        help="Commande générée depuis cette opération"
    )

    # === ÉTAT GLOBAL ===
    # Calculé d'après les vrais documents, pour ne jamais annoncer une étape
    # qui n'a pas eu lieu.
    auto_workflow_state = fields.Selection([
        ('draft', 'Brouillon'),
        ('sale_created', 'Commande créée'),
        ('sale_confirmed', 'Commande confirmée'),
        ('delivered', 'Livré'),
        ('invoiced', 'Facturé'),
        ('done', 'Terminé'),
    ], string='État Workflow', compute='_compute_gpl_workflow')

    gpl_next_step = fields.Selection([
        ('create', 'Créer la commande'),
        ('confirm', 'Confirmer la commande'),
        ('deliver', 'Livrer'),
        ('invoice', 'Facturer'),
        ('post', 'Valider la facture'),
    ], string='Prochaine étape', compute='_compute_gpl_workflow')

    gpl_lines_locked = fields.Boolean(
        string='Lignes verrouillées',
        compute='_compute_gpl_workflow',
        help="En mode pas à pas, les lignes ne changent plus une fois la commande créée"
    )

    def _is_simplified_mode(self):
        """Vérifie si le mode simplifié est activé (défaut : True).

        Odoo 19 : cpss_gpl_base persiste le paramètre sous forme de chaîne
        'True'/'False' (set_param(False) supprime la clé, donc un booléen ne
        peut pas y être stocké). Une chaîne 'False' étant truthy en Python,
        on la parse explicitement avec str2bool — le même parsing que celui
        utilisé par res.config.settings pour relire le champ.
        """
        value = self.env['ir.config_parameter'].sudo().get_param(
            'cpss_gpl.simplified_mode', True)
        return str2bool(value, True)

    # === SUIVI DES ÉTAPES ===
    def _get_active_sale_order(self):
        """Commande de l'opération, sauf si elle a été annulée.

        En sudo : un technicien sans droits de vente doit pouvoir voir l'état.
        """
        self.ensure_one()
        order = self.sudo().sale_order_id
        return order if order.state != 'cancel' else order.browse()

    def _get_pending_pickings(self, order):
        return order.picking_ids.filtered(
            lambda p: p.picking_type_code == 'outgoing' and p.state not in ('done', 'cancel')
        )

    def _get_order_invoices(self, order):
        return order.invoice_ids.filtered(
            lambda m: m.move_type == 'out_invoice' and m.state != 'cancel'
        )

    def _get_pending_step(self):
        """Première étape qui reste à faire, ou False"""
        self.ensure_one()
        order = self._get_active_sale_order()
        if not order:
            return 'create' if self._get_order_lines() else False
        if order.state in ('draft', 'sent'):
            return 'confirm'
        if self._get_pending_pickings(order):
            return 'deliver'
        invoices = self._get_order_invoices(order)
        if any(m.state == 'draft' for m in invoices):
            return 'post'
        if not invoices or order.invoice_status == 'to invoice':
            return 'invoice'
        return False

    @api.depends('state', 'sale_order_id')
    def _compute_gpl_workflow(self):
        simplified = self._is_simplified_mode()
        # En mode simplifié, les boutons ne servent qu'à reprendre une
        # opération terminée dont une étape automatique a échoué.
        visible_states = ('done',) if simplified else ('in_progress', 'done')
        for record in self:
            step = record._get_pending_step()
            order = record._get_active_sale_order()
            record.gpl_next_step = step if record.state in visible_states else False
            record.gpl_lines_locked = bool(order) and not simplified
            if not step and record.state == 'done':
                record.auto_workflow_state = 'done'
            elif not order:
                record.auto_workflow_state = 'draft'
            else:
                record.auto_workflow_state = {
                    'confirm': 'sale_created',
                    'deliver': 'sale_confirmed',
                    'invoice': 'delivered' if order.picking_ids else 'sale_confirmed',
                    'post': 'delivered' if order.picking_ids else 'sale_confirmed',
                }.get(step, 'invoiced')

    def _refresh_gpl_workflow(self):
        self.invalidate_recordset(['auto_workflow_state', 'gpl_next_step', 'gpl_lines_locked'])

    # === BOUTONS DU MODE PAS À PAS ===
    def _check_gpl_step(self, step):
        """Refuse un clic sur une étape déjà faite (page non rafraîchie)"""
        self.ensure_one()
        if self.state not in ('in_progress', 'done'):
            raise UserError(_("Démarrez d'abord l'opération."))
        if step == 'create' and not self._get_order_lines():
            raise UserError(_("Ajoutez au moins un produit ou un service avant de créer la commande."))
        if self._get_pending_step() != step:
            raise UserError(_("Cette étape n'est plus à faire. Rechargez la page pour voir la suivante."))

    def action_gpl_create_order(self):
        self._check_gpl_step('create')
        self._gpl_create_order()
        return True

    def action_gpl_confirm_order(self):
        self._check_gpl_step('confirm')
        self._gpl_confirm_order()
        return True

    def action_gpl_deliver(self):
        self._check_gpl_step('deliver')
        # button_validate() peut renvoyer un assistant (reliquat, SMS...)
        result = self._gpl_deliver()
        return result if isinstance(result, dict) else True

    def action_gpl_invoice(self):
        """Prépare la facture en brouillon et l'ouvre pour vérification"""
        self._check_gpl_step('invoice')
        invoice = self._gpl_create_invoice()
        return self._get_invoice_action(invoice)

    def action_gpl_open_invoice(self):
        self._check_gpl_step('post')
        invoices = self._get_order_invoices(self._get_active_sale_order())
        return self._get_invoice_action(invoices.filtered(lambda m: m.state == 'draft')[:1])

    def _get_invoice_action(self, invoice):
        return {
            'type': 'ir.actions.act_window',
            'name': _("Facture client"),
            'res_model': 'account.move',
            'res_id': invoice.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }

    # === MODE SIMPLIFIÉ ===
    def _run_automatic_workflow(self):
        """Enchaîne toutes les étapes restantes.

        Chaque étape est isolée : un échec annule seulement cette étape, il est
        noté dans l'historique et affiché, et l'opération reste terminée.
        Renvoie une action de notification en cas d'échec, sinon False.
        """
        self.ensure_one()
        errors = []

        def attempt(label, method):
            try:
                with self.env.cr.savepoint():
                    method()
                return True
            except psycopg2.OperationalError:
                raise  # conflit d'accès concurrent : Odoo relance la requête
            except Exception as error:
                _logger.warning("%s : échec de l'étape « %s »", self.name, label, exc_info=True)
                errors.append(_("%(step)s : %(error)s", step=label, error=error))
                return False

        if self._get_pending_step() == 'create' and not attempt(_("Commande"), self._gpl_create_order):
            return self._notify_workflow_errors(errors)
        if self._get_pending_step() == 'confirm' and not attempt(_("Confirmation"), self._gpl_confirm_order):
            return self._notify_workflow_errors(errors)

        order = self._get_active_sale_order()
        if not order:
            return False
        if self._get_pending_pickings(order):
            attempt(_("Livraison"), self._gpl_auto_deliver)
        if not self._get_order_invoices(order):
            attempt(_("Facture"), lambda: self._gpl_create_invoice().action_post())
        return self._notify_workflow_errors(errors)

    def _notify_workflow_errors(self, errors):
        self._refresh_gpl_workflow()
        if not errors:
            return False
        details = "\n".join(errors)
        self.message_post(body=_("Traitement automatique incomplet. %s", details))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Opération terminée, mais traitement automatique incomplet"),
                'message': _("%s\nCorrigez le problème, puis utilisez le bouton de l'étape restante.", details),
                'type': 'warning',
                'sticky': True,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def _gpl_auto_deliver(self):
        self._gpl_deliver(automatic=True)
        pending = self._get_pending_pickings(self._get_active_sale_order())
        if pending:
            raise UserError(_("Le bon %s n'a pas pu être validé.", ', '.join(pending.mapped('name'))))

    # === ÉTAPES ===
    def _gpl_create_order(self):
        """Crée le devis à partir des lignes de l'opération"""
        self.ensure_one()
        partner = self._get_partner()
        if not partner:
            raise UserError(_("Le véhicule n'a pas de client : renseignez-le avant de créer la commande."))
        self.sale_order_id = self.env['sale.order'].create({
            'partner_id': partner.id,
            'warehouse_id': self._get_warehouse().id,
            'pricelist_id': self._get_pricelist().id,
            'origin': self.name,
            'order_line': self._prepare_sale_order_lines(),
        })
        self._refresh_gpl_workflow()

    def _gpl_confirm_order(self):
        self.sale_order_id.action_confirm()
        self._refresh_gpl_workflow()

    def _gpl_create_invoice(self):
        """Crée la facture en brouillon depuis la commande"""
        invoice = self.sale_order_id._create_invoices()
        self._refresh_gpl_workflow()
        return invoice

    def _gpl_deliver(self, automatic=False):
        """Livre les produits avec les lots choisis sur l'opération.

        Mode pas à pas : un produit absent du stock bloque avec un message.
        Mode simplifié : la livraison est forcée, comme depuis toujours.
        """
        result = True
        for picking in self._get_pending_pickings(self.sale_order_id):
            if picking.state == 'draft':
                picking.action_confirm()
            # Un bon « prêt » peut n'être réservé qu'en partie : on complète
            if any(move.state != 'assigned' for move in picking.move_ids):
                picking.action_assign()
            self._gpl_fill_picking(picking, force=automatic)
            if automatic and not picking.company_id.has_received_warning_stock_sms:
                # Tant que la société n'a pas répondu à l'avertissement de
                # stock_sms, button_validate() ouvre un assistant au lieu de
                # valider : personne ne peut y répondre ici.
                picking = picking.with_context(skip_sms=True)
            result = picking.button_validate()
            if isinstance(result, dict):
                break
        self._refresh_gpl_workflow()
        return result

    def _gpl_fill_picking(self, picking, force):
        """Affecte les lots de l'opération au bon, puis contrôle les quantités"""
        delivered = self.sale_order_id.picking_ids.move_line_ids.filtered(
            lambda l: l.state == 'done').lot_id
        # [lot, quantité] : le lot d'un kit est celui du réservoir qu'il contient,
        # on compare donc toujours le produit du lot à celui du mouvement.
        available = [
            [line.lot_id, line.quantity] for line in self._get_order_lines()
            if line.lot_id and not (line.lot_id in delivered and line.lot_id.product_id.tracking == 'serial')
        ]
        missing = []
        for move in picking.move_ids.filtered(lambda m: m.state not in ('done', 'cancel')):
            rounding = move.product_uom.rounding
            remaining = move.product_uom_qty
            chosen = []
            for entry in available:
                lot, quantity = entry
                if lot.product_id != move.product_id or quantity <= 0 or remaining <= 0:
                    continue
                taken = min(quantity, remaining)
                if move.product_id.tracking == 'lot':
                    taken = remaining  # un même lot couvre toute la quantité du kit
                entry[1] -= taken
                remaining -= taken
                chosen.append((lot, taken))

            if chosen:
                if remaining > 0:
                    missing.append(_("%s : il manque un numéro de série", move.product_id.display_name))
                    continue
                move.move_line_ids.unlink()
                for lot, quantity in chosen:
                    quant = self.env['stock.quant'].search([
                        ('lot_id', '=', lot.id),
                        ('location_id', 'child_of', move.location_id.id),
                        ('quantity', '>=', quantity),
                    ], limit=1)
                    if not quant and not force:
                        missing.append(_("%(product)s : le n° %(lot)s n'est pas en stock",
                                         product=move.product_id.display_name, lot=lot.name))
                        continue
                    self._gpl_add_move_line(move, picking, quantity, lot, quant.location_id)
            elif float_compare(move.quantity, move.product_uom_qty, precision_rounding=rounding) < 0:
                if force:
                    self._gpl_add_move_line(move, picking, move.product_uom_qty - move.quantity)
                else:
                    missing.append(_("%(product)s : %(done)g en stock sur %(asked)g demandé(s)",
                                     product=move.product_id.display_name,
                                     done=move.quantity, asked=move.product_uom_qty))
        if missing:
            raise UserError(_("Livraison impossible :\n%s", "\n".join(missing)))

    def _gpl_add_move_line(self, move, picking, quantity, lot=False, location=False):
        self.env['stock.move.line'].create({
            'move_id': move.id,
            'picking_id': picking.id,
            'product_id': move.product_id.id,
            'product_uom_id': move.product_uom.id,
            'location_id': (location or move.location_id).id,
            'location_dest_id': move.location_dest_id.id,
            'quantity': quantity,
            'lot_id': lot.id if lot else False,
        })

    def _check_can_cancel_operation(self):
        """Une opération ne s'annule pas en laissant sa commande active"""
        order = self._get_active_sale_order()
        if order:
            raise UserError(_("Annulez d'abord la commande %s, puis l'opération.", order.name))

    def _prepare_sale_order_lines(self):
        """Prépare les lignes de la commande de vente"""
        lines = []
        for line in self._get_order_lines():
            line_vals = {
                'product_id': line.product_id.id,
                'name': line.name or line.product_id.name,
                #'lot_id': line.lot_id.id,
                'product_uom_qty': line.quantity,
                'price_unit': line.price_unit,
                'product_uom_id': line.product_id.uom_id.id,
            }
            lines.append((0, 0, line_vals))
        return lines

    # === À COMPLÉTER PAR LES MODÈLES ===
    def _get_partner(self):
        """Retourne le partenaire pour la commande"""
        # À implémenter dans les modèles héritiers
        raise NotImplementedError("_get_partner doit être implémenté dans le modèle héritier")

    def _get_order_lines(self):
        """Retourne les lignes pour la commande"""
        # À implémenter dans les modèles héritiers
        raise NotImplementedError("_get_order_lines doit être implémenté dans le modèle héritier")

    def _get_warehouse(self):
        """Retourne l'entrepôt par défaut"""
        # 1. Entrepôt configuré pour GPL
        warehouse_id = self.env['ir.config_parameter'].sudo().get_param('cpss_gpl.default_warehouse_id')
        if warehouse_id:
            try:
                warehouse = self.env['stock.warehouse'].browse(int(warehouse_id))
                if warehouse.exists():
                    return warehouse
            except (ValueError, TypeError):
                pass

        # 2. Entrepôt par défaut de la société
        return self.env['stock.warehouse'].search([
            ('company_id', '=', self.env.company.id)
        ], limit=1)

    def _get_pricelist(self):
        """Retourne la liste de prix par défaut"""
        # 1. Pricelist configurée pour GPL
        pricelist_id = self.env['ir.config_parameter'].sudo().get_param('cpss_gpl.default_pricelist_id')
        if pricelist_id:
            try:
                pricelist = self.env['product.pricelist'].browse(int(pricelist_id))
                if pricelist.exists():
                    return pricelist
            except (ValueError, TypeError):
                pass

        # 2. Pricelist du client si configurée
        partner = self._get_partner()
        if partner and partner.property_product_pricelist:
            return partner.property_product_pricelist

        # 3. Pricelist par défaut de la société
        return self.env['product.pricelist'].search([
            ('currency_id', '=', self.env.company.currency_id.id)
        ], limit=1)
