# -*- coding: utf-8 -*-

from odoo import models, fields


class IrConfigSetting(models.TransientModel):
    _inherit = 'res.config.settings'

    sale_merge_duplicate_line = fields.Boolean(
        related='company_id.sale_merge_duplicate_line', string='Merge Duplicate Line in Sale', readonly=False)
    invoice_merge_duplicate_line = fields.Boolean(
        related='company_id.invoice_merge_duplicate_line', string='Merge Duplicate Line in Invoice', readonly=False)


class ResCompany(models.Model):
    _inherit = 'res.company'

    sale_merge_duplicate_line = fields.Boolean('Merge Duplicate Line in Sale')
    invoice_merge_duplicate_line = fields.Boolean('Merge Duplicate Line in Invoice')

