# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def action_merge_order_line(self):
        for order in self:
            if order.state in ['done', 'cancel']:
                raise ValidationError(_('Order might be in locked or cancel state!'))
            
            grouped_lines = {}
            lines_to_unlink = self.env['sale.order.line']
            diff_price_products = set()
            product_occurrences = {} # To track if a product appears with different prices

            for line in order.order_line:
                if not line.product_id or line.display_type:
                    continue

                # Track if this product has been seen with a different price/tax
                product_id = line.product_id.id
                tax_ids = tuple(sorted(line.tax_id.ids))
                price_key = (line.price_unit, tax_ids, line.product_uom.id)

                if product_id not in product_occurrences:
                    product_occurrences[product_id] = {price_key}
                else:
                    if price_key not in product_occurrences[product_id]:
                        diff_price_products.add(line.product_id.display_name)
                    product_occurrences[product_id].add(price_key)

                # Standard grouping criteria
                key = (product_id, line.price_unit, tax_ids, line.product_uom.id)

                if key not in grouped_lines:
                    grouped_lines[key] = line
                else:
                    first_line = grouped_lines[key]
                    first_line.product_uom_qty += line.product_uom_qty
                    lines_to_unlink |= line

            if lines_to_unlink:
                if order.state in ['draft', 'sent']:
                    lines_to_unlink.unlink()
                elif order.state == 'sale':
                    # For confirmed orders, we set qty to 0 instead of deleting
                    # to maintain integrity of delivery/invoicing
                    for line in lines_to_unlink:
                        line.product_uom_qty = 0.0


            if diff_price_products:
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Merged with skipped lines'),
                        'message': _('Some lines for the following products were NOT merged due to different prices or taxes: %s') % (', '.join(diff_price_products)),
                        'sticky': False,
                        'type': 'warning',
                    }
                }



    @api.model_create_multi
    def create(self, vals_list):
        orders = super(SaleOrder, self).create(vals_list)
        for order in orders:
            if self.env.company.sale_merge_duplicate_line:
                order.action_merge_order_line()
        return orders

    def write(self, values):
        res = super(SaleOrder, self).write(values)
        for order in self:
            if self.env.company.sale_merge_duplicate_line:
                order.action_merge_order_line()
        return res

