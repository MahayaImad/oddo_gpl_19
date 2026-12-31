from odoo import models, fields, api, _
from odoo.exceptions import UserError


class GplVehicleOverride(models.Model):
    """Extension du modèle véhicule pour intégration avec les opérations"""
    _inherit = 'gpl.vehicle'


    # === CHAMPS CALCULÉS ===
    operation_count = fields.Integer(
        string='Nombre d\'opérations',
        compute='_compute_operation_count',
        help="Nombre total d'opérations effectuées sur ce véhicule"
    )

    installation_count = fields.Integer(
        string='Installations',
        compute='_compute_operation_count'
    )

    repair_count = fields.Integer(
        string='Réparations',
        compute='_compute_operation_count'
    )

    inspection_count = fields.Integer(
        string='Contrôles',
        compute='_compute_operation_count'
    )

    testing_count = fields.Integer(
        string='Tests réservoir',
        compute='_compute_operation_count'
    )

    @api.depends()  # Pas de dépendance pour éviter les recalculs constants
    def _compute_operation_count(self):
        """Calcule le nombre d'opérations pour chaque véhicule"""
        for vehicle in self:
            # Compteur installations
            installation_count = self.env['gpl.service.installation'].search_count([
                ('vehicle_id', '=', vehicle.id)
            ])

            # Compteur réparations
            repair_count = self.env['gpl.repair.order'].search_count([
                ('vehicle_id', '=', vehicle.id)
            ])

            # Compteur contrôles
            inspection_count = self.env['gpl.inspection'].search_count([
                ('vehicle_id', '=', vehicle.id)
            ])

            # Compteur tests réservoirs
            testing_count = self.env['gpl.reservoir.testing'].search_count([
                ('vehicle_id', '=', vehicle.id)
            ])

            # Attribution des valeurs
            vehicle.installation_count = installation_count
            vehicle.repair_count = repair_count
            vehicle.inspection_count = inspection_count
            vehicle.testing_count = testing_count
            vehicle.operation_count = installation_count + repair_count + inspection_count + testing_count

    # === ACTION SMART BUTTONS ===
    def action_view_installations(self):
        """Smart button pour voir les installations du véhicule"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Installations - %s') % self.license_plate,
            'res_model': 'gpl.service.installation',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.id)],
            'context': {'default_vehicle_id': self.id},
        }

    def action_view_repairs(self):
        """Smart button pour voir les réparations du véhicule"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Réparations - %s') % self.license_plate,
            'res_model': 'gpl.repair.order',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.id)],
            'context': {'default_vehicle_id': self.id},
        }

    def action_view_inspections(self):
        """Smart button pour voir les contrôles du véhicule"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Contrôles - %s') % self.license_plate,
            'res_model': 'gpl.inspection',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.id)],
            'context': {'default_vehicle_id': self.id},
        }

    def action_view_testings(self):
        """Smart button pour voir les tests réservoir du véhicule"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Tests Réservoir - %s') % self.license_plate,
            'res_model': 'gpl.reservoir.testing',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.id)],
            'context': {'default_vehicle_id': self.id},
        }

    def action_start_service(self):
        """Vérifie le rendez-vous avant de démarrer le service"""
        self.ensure_one()

        # Vérifier qu'un service est planifié
        if not self.next_service_type:
            raise UserError(_("Aucun type de service défini pour ce véhicule."))

        if not self.appointment_date:
            raise UserError(_("Aucun rendez-vous programmé pour ce véhicule."))

        # Le rendez-vous crée lui-même le document d'opération et le lie :
        # en créer un second ici ferait un doublon.
        return super().action_start_service()

    # === MÉTHODES UTILITAIRES ===

    @api.model
    def get_service_type_display(self):
        """Retourne les types de service disponibles pour affichage"""
        return [
            ('installation', 'Installation GPL'),
            ('repair', 'Réparation'),
            ('inspection', 'Contrôle Technique'),
            ('testing', 'Réépreuve Réservoir'),
        ]

    def action_view_related_operations(self):
        """Affiche toutes les opérations liées à ce véhicule"""
        self.ensure_one()

        # Rechercher tous les documents d'opération liés
        installations = self.env['gpl.service.installation'].search([('vehicle_id', '=', self.id)])
        repairs = self.env['gpl.repair.order'].search([('vehicle_id', '=', self.id)])
        inspections = self.env['gpl.inspection'].search([('vehicle_id', '=', self.id)])
        testings = self.env['gpl.reservoir.testing'].search([('vehicle_id', '=', self.id)])

        # Créer un contexte avec les IDs pour filtrage
        context = {
            'installation_ids': installations.ids,
            'repair_ids': repairs.ids,
            'inspection_ids': inspections.ids,
            'testing_ids': testings.ids,
            'default_vehicle_id': self.id,
        }

        return {
            'type': 'ir.actions.act_window',
            'name': _('Opérations - %s') % self.license_plate,
            'res_model': 'gpl.vehicle.operations.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': context,
        }


# === WIZARD POUR AFFICHER LES OPÉRATIONS LIÉES ===
class GplVehicleOperationsWizard(models.TransientModel):
    """Wizard pour afficher toutes les opérations d'un véhicule"""
    _name = 'gpl.vehicle.operations.wizard'
    _description = 'Opérations du véhicule GPL'

    vehicle_id = fields.Many2one('gpl.vehicle', 'Véhicule', required=True)

    # Compteurs
    installation_count = fields.Integer('Installations', compute='_compute_operation_counts')
    repair_count = fields.Integer('Réparations', compute='_compute_operation_counts')
    inspection_count = fields.Integer('Contrôles', compute='_compute_operation_counts')
    testing_count = fields.Integer('Tests réservoir', compute='_compute_operation_counts')

    @api.depends('vehicle_id')
    def _compute_operation_counts(self):
        for wizard in self:
            if wizard.vehicle_id:
                wizard.installation_count = self.env['gpl.service.installation'].search_count(
                    [('vehicle_id', '=', wizard.vehicle_id.id)])
                wizard.repair_count = self.env['gpl.repair.order'].search_count(
                    [('vehicle_id', '=', wizard.vehicle_id.id)])
                wizard.inspection_count = self.env['gpl.inspection'].search_count(
                    [('vehicle_id', '=', wizard.vehicle_id.id)])
                wizard.testing_count = self.env['gpl.reservoir.testing'].search_count(
                    [('vehicle_id', '=', wizard.vehicle_id.id)])
            else:
                wizard.installation_count = wizard.repair_count = wizard.inspection_count = wizard.testing_count = 0

    def action_view_installations(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Installations',
            'res_model': 'gpl.service.installation',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.vehicle_id.id)],
        }

    def action_view_repairs(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Réparations',
            'res_model': 'gpl.repair.order',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.vehicle_id.id)],
        }

    def action_view_inspections(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Contrôles',
            'res_model': 'gpl.inspection',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.vehicle_id.id)],
        }

    def action_view_testings(self):
        return {
            'type': 'ir.actions.act_window',
            'name': 'Tests réservoir',
            'res_model': 'gpl.reservoir.testing',
            'view_mode': 'list,form',
            'domain': [('vehicle_id', '=', self.vehicle_id.id)],
        }
