import logging
from odoo import models, fields, api, _
from odoo.tools import float_round

_logger = logging.getLogger(__name__)


class AccountMove(models.Model):
    _inherit = 'account.move'

    def action_merge_invoice_line(self):
        for move in self:
            if move.state != 'draft':
                continue

            _logger.info("Starting merge of invoice lines for move %s", move.name)
            grouped_lines = {}
            lines_to_unlink = self.env['account.move.line']
            diff_price_products = set()
            product_occurrences = {}
            
            # Map to hold aggregated values for the 'first' lines
            updates_map = {} # first_line -> {'quantity': X, 'sale_line_ids': set(), 'purchase_line_id': ID}

            for line in move.invoice_line_ids:
                if not line.product_id or line.display_type in ('line_section', 'line_note'):
                    continue


                product_id = line.product_id.id
                tax_ids = tuple(sorted(line.tax_ids.ids))
                # Analytic distribution can be a dict or False
                analytic_distribution = line.analytic_distribution or {}
                analytic_key = str(dict(sorted(analytic_distribution.items()))) if analytic_distribution else "{}"
                
                purchase_line_id = line.purchase_line_id.id if hasattr(line, 'purchase_line_id') else False
                price_key = (line.price_unit, tax_ids, line.account_id.id, analytic_key, line.product_uom_id.id, purchase_line_id)

                if product_id not in product_occurrences:
                    product_occurrences[product_id] = {price_key}
                else:
                    if price_key not in product_occurrences[product_id]:
                        diff_price_products.add(line.product_id.display_name)
                        _logger.info("Product %s has different prices/taxes/accounts/analytics/PO, skipping merge for this specific line", line.product_id.display_name)
                    product_occurrences[product_id].add(price_key)

                key = (product_id, line.price_unit, tax_ids, line.account_id.id, analytic_key, line.product_uom_id.id, purchase_line_id)
                
                # Helper to build initial qty map for a line
                def get_qty_map(line_rec):
                    if hasattr(line_rec, 'sale_line_qty_map') and line_rec.sale_line_qty_map:
                        return line_rec.sale_line_qty_map.copy()
                    return {str(sol.id): line_rec.quantity for sol in line_rec.sale_line_ids} if hasattr(line_rec, 'sale_line_ids') else {}

                if key not in grouped_lines:
                    grouped_lines[key] = line
                    updates_map[line] = {
                        'quantity': line.quantity,
                        'sale_line_ids': set(line.sale_line_ids.ids) if hasattr(line, 'sale_line_ids') else set(),
                        'purchase_line_id': purchase_line_id,
                        'sale_line_qty_map': get_qty_map(line)
                    }
                else:
                    first_line = grouped_lines[key]
                    updates_map[first_line]['quantity'] += line.quantity
                    if hasattr(line, 'sale_line_ids'):
                        updates_map[first_line]['sale_line_ids'].update(line.sale_line_ids.ids)
                        # Add quantities to the map
                        line_map = get_qty_map(line)
                        for sol_id_str, qty in line_map.items():
                            updates_map[first_line]['sale_line_qty_map'][sol_id_str] = updates_map[first_line]['sale_line_qty_map'].get(sol_id_str, 0.0) + qty
                    
                    lines_to_unlink |= line
                    _logger.info("Found duplicate for line %s (product: %s), adding to merge list", line.id, line.product_id.display_name)

            # Apply aggregated updates
            for first_line, vals in updates_map.items():
                # Precision rounding based on UoM
                rounded_qty = float_round(vals['quantity'], precision_rounding=first_line.product_uom_id.rounding or 0.01)
                
                if rounded_qty == 0:
                    has_links = False
                    if hasattr(first_line, 'sale_line_ids') and vals['sale_line_ids']:
                        has_links = True
                    if hasattr(first_line, 'purchase_line_id') and vals['purchase_line_id']:
                        has_links = True
                    
                    if not has_links:
                        _logger.info("Line %s resulted in 0.0 quantity and has no links, marking for deletion", first_line.id)
                        lines_to_unlink |= first_line
                        continue
                    else:
                        _logger.info("Line %s resulted in 0.0 quantity but has links, keeping line at 0.0 to preserve links", first_line.id)

                write_vals = {}
                if rounded_qty != first_line.quantity:
                    write_vals['quantity'] = rounded_qty
                
                if vals['sale_line_ids'] and set(first_line.sale_line_ids.ids) != vals['sale_line_ids']:
                    write_vals['sale_line_ids'] = [fields.Command.set(list(vals['sale_line_ids']))]
                
                if vals.get('sale_line_qty_map') and first_line.sale_line_qty_map != vals['sale_line_qty_map']:
                    write_vals['sale_line_qty_map'] = vals['sale_line_qty_map']

                if write_vals:
                    _logger.info("Updating target line %s with new values: %s", first_line.id, write_vals)
                    first_line.write(write_vals)

            if lines_to_unlink:
                _logger.info("Unlinking %s redundant/zero lines", len(lines_to_unlink))
                lines_to_unlink.unlink()

            if diff_price_products:
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Merged with skipped lines'),
                        'message': _('Some lines for the following products were NOT merged due to different prices, taxes or accounts: %s') % (', '.join(diff_price_products)),
                        'sticky': False,
                        'type': 'warning',
                    }
                }

    @api.model_create_multi
    def create(self, vals_list):
        moves = super(AccountMove, self).create(vals_list)
        for move in moves:
            if self.env.company.invoice_merge_duplicate_line:
                move.action_merge_invoice_line()
        return moves

    def write(self, vals):
        res = super(AccountMove, self).write(vals)
        for move in self:
            if self.env.company.invoice_merge_duplicate_line:
                move.action_merge_invoice_line()
        return res


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    sale_line_qty_map = fields.Json(string='Sale Line Quantity Map', help='Map of SO line IDs to quantities for accurate status tracking')


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    @api.depends('invoice_lines.move_id.state', 'invoice_lines.quantity', 'invoice_lines.sale_line_qty_map')
    def _compute_qty_invoiced(self):
        super()._compute_qty_invoiced()
        for line in self:
            adjusted_qty = 0.0
            found_adjusted = False
            # Odoo 18 uses line._get_invoice_lines() which is already filtered/context-aware
            for inv_line in line._get_invoice_lines():
                if inv_line.move_id.state != 'cancel' and inv_line.sale_line_qty_map:
                    sol_id_str = str(line.id)
                    if sol_id_str in inv_line.sale_line_qty_map:
                        mapped_qty = inv_line.sale_line_qty_map[sol_id_str]
                        adjusted_qty += inv_line.product_uom_id._compute_quantity(mapped_qty, line.product_uom)
                        found_adjusted = True
                    else:
                        adjusted_qty += inv_line.product_uom_id._compute_quantity(inv_line.quantity, line.product_uom)
                elif inv_line.move_id.state != 'cancel':
                    # Standard case: add full quantity of invoice line
                    adjusted_qty += inv_line.product_uom_id._compute_quantity(inv_line.quantity, line.product_uom)
            
            if found_adjusted:
                line.qty_invoiced = adjusted_qty
