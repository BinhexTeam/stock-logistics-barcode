# Copyright 2026 Binhex <https://www.binhex.cloud>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import Command
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestStockBarcodesScannerFixes(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.partner = cls.env["res.partner"].create({"name": "Scanner Test Partner"})
        cls.loc_stock = cls.env["stock.location"].create(
            {
                "name": "Test Stock Loc",
                "usage": "internal",
                "company_id": cls.company.id,
            }
        )
        cls.loc_output = cls.env["stock.location"].create(
            {
                "name": "Test Output Loc",
                "usage": "internal",
                "company_id": cls.company.id,
            }
        )
        cls.loc_customer = cls.env.ref("stock.stock_location_customers")
        cls.warehouse = cls.env["stock.warehouse"].search(
            [("company_id", "=", cls.company.id)], limit=1
        )
        cls.picking_type_pick = cls.env["stock.picking.type"].create(
            {
                "name": "Test Pick",
                "code": "internal",
                "sequence_code": "TPICK",
                "warehouse_id": cls.warehouse.id,
                "default_location_src_id": cls.loc_stock.id,
                "default_location_dest_id": cls.loc_output.id,
                "barcode_option_group_id": False,
                "company_id": cls.company.id,
            }
        )
        cls.picking_type_out = cls.env["stock.picking.type"].create(
            {
                "name": "Test Delivery 2-Step",
                "code": "outgoing",
                "sequence_code": "TOUT2",
                "warehouse_id": cls.warehouse.id,
                "default_location_src_id": cls.loc_output.id,
                "default_location_dest_id": cls.loc_customer.id,
                "barcode_option_group_id": False,
                "company_id": cls.company.id,
            }
        )
        cls.picking_type_out_1step = cls.env["stock.picking.type"].create(
            {
                "name": "Test Delivery 1-Step",
                "code": "outgoing",
                "sequence_code": "TOUT1",
                "warehouse_id": cls.warehouse.id,
                "default_location_src_id": cls.loc_stock.id,
                "default_location_dest_id": cls.loc_customer.id,
                "barcode_option_group_id": False,
                "company_id": cls.company.id,
            }
        )

        cls.product = cls.env["product.product"].create(
            {
                "name": "Test Cookie",
                "type": "product",
                "barcode": "TESTCOOKIE001",
            }
        )
        cls.uom_unit = cls.env.ref("uom.product_uom_unit")
        cls.uom_dozen = cls.env.ref("uom.product_uom_dozen")
        cls.option_group_ope = cls.env.ref(
            "stock_barcodes.stock_barcodes_option_group_operation"
        )

    def _create_quant(self, product, location, qty):
        self.env["stock.quant"]._update_available_quantity(product, location, qty)
        return self.env["stock.quant"]._gather(product, location, strict=True)

    def _scan_barcode(self, wiz, barcode):
        wiz.on_barcode_scanned(barcode)
        return wiz.process_barcode(barcode)

    def _open_scanner(self, picking):
        action = picking.action_barcode_scan()
        return self.env["wiz.stock.barcodes.read.picking"].browse(action["res_id"])

    def _create_pick_and_delivery(self, demand_qty, stock_qty=10.0, uom=None):
        """Create a chained 2-step Pick -> Delivery pair with fresh locations."""
        uom = uom or self.product.uom_id
        if stock_qty:
            self._create_quant(self.product, self.loc_stock, stock_qty)
        pick = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_pick.id,
                "location_id": self.loc_stock.id,
                "location_dest_id": self.loc_output.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": demand_qty,
                            "product_uom": uom.id,
                            "location_id": self.loc_stock.id,
                            "location_dest_id": self.loc_output.id,
                        }
                    )
                ],
            }
        )
        delivery = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_out.id,
                "location_id": self.loc_output.id,
                "location_dest_id": self.loc_customer.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": demand_qty,
                            "product_uom": uom.id,
                            "location_id": self.loc_output.id,
                            "location_dest_id": self.loc_customer.id,
                            "move_orig_ids": [Command.link(pick.move_ids.id)],
                        }
                    )
                ],
            }
        )
        pick.action_confirm()
        pick.action_assign()
        delivery.action_confirm()
        return pick, delivery

    # ------------------------------------------------------------------
    # Slice 1: Extra move line creation must not double-reserve quants
    # ------------------------------------------------------------------
    def test_extra_move_line_no_double_reservation(self):
        quant = self._create_quant(self.product, self.loc_output, 10.0)
        picking = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_out.id,
                "location_id": self.loc_output.id,
                "location_dest_id": self.loc_customer.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": 3.0,
                            "product_uom": self.uom_unit.id,
                            "location_id": self.loc_output.id,
                            "location_dest_id": self.loc_customer.id,
                        }
                    )
                ],
            }
        )
        picking.action_confirm()
        picking.do_unreserve()
        move = picking.move_ids
        # Reserve 1 unit first (mimicking DC/OUT/00168 line 772)
        self.env["stock.move.line"].create(
            {
                "picking_id": picking.id,
                "move_id": move.id,
                "product_id": self.product.id,
                "product_uom_id": self.uom_unit.id,
                "location_id": self.loc_output.id,
                "location_dest_id": self.loc_customer.id,
                "quantity": 1.0,
            }
        )
        quant.invalidate_recordset()
        self.assertEqual(quant.reserved_quantity, 1.0)

        wiz = self._open_scanner(picking)
        wiz.product_id = self.product
        wiz.location_id = self.loc_output
        wiz.location_dest_id = self.loc_customer
        wiz.product_qty = 2.0

        extra_line = wiz.create_new_stock_move_line(move, 2.0)
        self.assertEqual(extra_line.quantity, 2.0)
        self.assertEqual(extra_line.qty_picked, 2.0)
        self.assertTrue(extra_line.picked)
        quant.invalidate_recordset()
        # Must reserve 1 + 2 = 3, NOT 1 + 4 = 5
        self.assertEqual(quant.reserved_quantity, 3.0)

        # Pick the first line too and validate -> reserved_quantity must drop to 0
        picking.move_line_ids.filtered(lambda ln: ln.id != extra_line.id).write(
            {"qty_picked": 1.0}
        )
        self.env["ir.attachment"].create(
            {
                "name": f"{picking.name}_signed_delivery_slip.pdf",
                "res_model": "stock.picking",
                "res_id": picking.id,
                "raw": b"%PDF-1.4",
            }
        )
        picking.with_context(
            skip_backorder=True,
            picking_ids_not_to_backorder=picking.ids,
            skip_sms=True,
        ).button_validate()
        self.assertEqual(picking.state, "done")
        quant.invalidate_recordset()
        self.assertEqual(quant.reserved_quantity, 0.0)
        self.assertEqual(quant.quantity, 7.0)

    def test_extra_move_line_no_double_reservation_other_uom(self):
        quant = self._create_quant(self.product, self.loc_output, 50.0)
        picking = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_out.id,
                "location_id": self.loc_output.id,
                "location_dest_id": self.loc_customer.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": 3.0,
                            "product_uom": self.uom_dozen.id,
                            "location_id": self.loc_output.id,
                            "location_dest_id": self.loc_customer.id,
                        }
                    )
                ],
            }
        )
        picking.action_confirm()
        picking.do_unreserve()
        move = picking.move_ids
        wiz = self._open_scanner(picking)
        wiz.product_id = self.product
        wiz.location_id = self.loc_output
        wiz.location_dest_id = self.loc_customer
        wiz.product_qty = 2.0

        extra_line = wiz.create_new_stock_move_line(move, 2.0)
        self.assertEqual(extra_line.quantity, 2.0)
        self.assertEqual(extra_line.qty_picked, 2.0)
        quant.invalidate_recordset()
        # 2 Dozen = 24 Units reserved, NOT 48
        self.assertEqual(quant.reserved_quantity, 24.0)

        # Validate picking -> reserved_quantity returns to 0 and stock drops by 24
        self.env["ir.attachment"].create(
            {
                "name": f"{picking.name}_signed_delivery_slip.pdf",
                "res_model": "stock.picking",
                "res_id": picking.id,
                "raw": b"%PDF-1.4",
            }
        )
        picking.with_context(
            skip_backorder=True,
            picking_ids_not_to_backorder=picking.ids,
            skip_sms=True,
        ).button_validate()
        self.assertEqual(picking.state, "done")
        quant.invalidate_recordset()
        self.assertEqual(quant.reserved_quantity, 0.0)
        self.assertEqual(quant.quantity, 26.0)

    # ------------------------------------------------------------------
    # Slice 2: Preserve reserved line.quantity during scan & fix states
    # ------------------------------------------------------------------
    def test_partial_scan_preserves_reserved_quantity_and_state(self):
        pick, delivery = self._create_pick_and_delivery(demand_qty=5.0, stock_qty=10.0)
        quant_stock = self.env["stock.quant"]._gather(
            self.product, self.loc_stock, strict=True
        )
        move_line = pick.move_line_ids
        self.assertEqual(len(move_line), 1)
        self.assertEqual(move_line.quantity, 5.0)
        self.assertEqual(quant_stock.reserved_quantity, 5.0)

        wiz = self._open_scanner(pick)
        todo_line = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(len(todo_line), 1)
        self.assertEqual(todo_line.state, "pending")
        self.assertEqual(todo_line.qty_picked, 0.0)

        # Scan 1 of 5: line.quantity and reservation must stay 5.0
        res1 = self._scan_barcode(wiz, self.product.barcode)
        self.assertTrue(res1)
        move_line.invalidate_recordset()
        quant_stock.invalidate_recordset()
        self.assertEqual(move_line.qty_picked, 1.0)
        self.assertTrue(move_line.picked)
        self.assertEqual(move_line.quantity, 5.0)
        self.assertEqual(quant_stock.reserved_quantity, 5.0)
        self.assertEqual(move_line.barcode_scan_state, "pending")
        todo_line = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_line.state, "pending")

        # Scan 2 of 5
        res2 = self._scan_barcode(wiz, self.product.barcode)
        self.assertTrue(res2)
        move_line.invalidate_recordset()
        self.assertEqual(move_line.qty_picked, 2.0)
        self.assertEqual(move_line.quantity, 5.0)
        self.assertEqual(move_line.barcode_scan_state, "pending")

        # Reset line: qty_picked back to 0, reservation preserved
        todo_line = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        todo_line.action_reset_lines()
        move_line.invalidate_recordset()
        self.assertEqual(move_line.qty_picked, 0.0)
        self.assertFalse(move_line.picked)
        self.assertEqual(move_line.quantity, 5.0)
        self.assertEqual(move_line.barcode_scan_state, "pending")

        # Scan 2 of 5 and validate partial pick without backorder
        self._scan_barcode(wiz, self.product.barcode)
        self._scan_barcode(wiz, self.product.barcode)
        pick.with_context(
            skip_backorder=True,
            picking_ids_not_to_backorder=pick.ids,
            skip_sms=True,
        ).button_validate()
        self.assertEqual(pick.state, "done")
        self.assertEqual(pick.move_ids.quantity, 2.0)
        quant_stock.invalidate_recordset()
        self.assertEqual(quant_stock.reserved_quantity, 0.0)
        self.assertEqual(quant_stock.quantity, 8.0)
        delivery.invalidate_recordset()
        self.assertEqual(sum(delivery.move_line_ids.mapped("quantity")), 2.0)

    def test_barcode_scan_state_other_uom(self):
        self._create_quant(self.product, self.loc_stock, 100.0)
        pick, _delivery = self._create_pick_and_delivery(
            demand_qty=2.0, stock_qty=0.0, uom=self.uom_dozen
        )
        line = pick.move_line_ids
        self.assertEqual(line.quantity, 2.0)
        self.assertEqual(line.quantity_product_uom, 24.0)
        self.assertEqual(line.barcode_scan_state, "pending")

        line.write({"qty_picked": 1.0})
        self.assertEqual(line.barcode_scan_state, "pending")

        line.write({"qty_picked": 2.0})
        self.assertEqual(line.barcode_scan_state, "done")

    # ------------------------------------------------------------------
    # Slice 3: Consistent & stable card + manual header totals
    # ------------------------------------------------------------------
    def test_pick_totals_card_and_header_stable_on_scan(self):
        pick, _delivery = self._create_pick_and_delivery(demand_qty=5.0, stock_qty=5.0)
        wiz = self._open_scanner(pick)
        todo_line = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_line.product_uom_qty, 5.0)
        self.assertEqual(todo_line.qty_picked, 0.0)
        wiz.product_id = self.product
        self.assertEqual(wiz.total_product_uom_qty, 5.0)
        self.assertEqual(wiz.total_product_qty_done, 0.0)

        # After 1st scan, total must stay 5.0 (NOT drop to 1.0!)
        self._scan_barcode(wiz, self.product.barcode)
        todo_line = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_line.qty_picked, 1.0)
        self.assertEqual(todo_line.product_uom_qty, 5.0)
        self.assertEqual(todo_line.qty_picked_rest, 4.0)
        wiz.product_id = self.product
        self.assertEqual(wiz.total_product_uom_qty, 5.0)
        self.assertEqual(wiz.total_product_qty_done, 1.0)

    def test_pick_partial_stock_shows_demand_total(self):
        pick, _delivery = self._create_pick_and_delivery(demand_qty=5.0, stock_qty=3.0)
        self.assertEqual(pick.move_line_ids.quantity, 3.0)
        wiz = self._open_scanner(pick)
        todo_line = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_line.product_uom_qty, 5.0)
        wiz.product_id = self.product
        self.assertEqual(wiz.total_product_uom_qty, 5.0)

        self._scan_barcode(wiz, self.product.barcode)
        todo_line = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_line.qty_picked, 1.0)
        self.assertEqual(todo_line.product_uom_qty, 5.0)

    def test_delivery_2step_totals_card_and_header_match_pick_prepared(self):
        # Carl's exact example: 5 cases ordered, 3 cases picked -> Delivery shows 3
        pick, delivery = self._create_pick_and_delivery(demand_qty=5.0, stock_qty=10.0)
        wiz_pick = self._open_scanner(pick)
        for _ in range(3):
            self.assertTrue(self._scan_barcode(wiz_pick, self.product.barcode))
        pick.with_context(
            skip_backorder=True,
            picking_ids_not_to_backorder=pick.ids,
            skip_sms=True,
        ).button_validate()
        self.assertEqual(pick.state, "done")
        self.assertEqual(pick.move_ids.quantity, 3.0)

        wiz_out = self._open_scanner(delivery)
        todo_line = wiz_out.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        extra_lines = wiz_out.todo_line_ids.filtered("is_extra_line")
        self.assertEqual(len(todo_line), 1)
        self.assertFalse(extra_lines)
        self.assertEqual(todo_line.product_uom_qty, 3.0)
        self.assertEqual(todo_line.qty_picked, 0.0)
        wiz_out.product_id = self.product
        self.assertEqual(wiz_out.total_product_uom_qty, 3.0)
        self.assertEqual(wiz_out.total_product_qty_done, 0.0)

        # After 1st scan: 1 / 3 in BOTH card and manual header
        self.assertTrue(self._scan_barcode(wiz_out, self.product.barcode))
        todo_line = wiz_out.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_line.qty_picked, 1.0)
        self.assertEqual(todo_line.product_uom_qty, 3.0)
        wiz_out.product_id = self.product
        self.assertEqual(wiz_out.total_product_uom_qty, 3.0)
        self.assertEqual(wiz_out.total_product_qty_done, 1.0)

        # After 2nd and 3rd scan: 3 / 3 and done
        self.assertTrue(self._scan_barcode(wiz_out, self.product.barcode))
        self.assertTrue(self._scan_barcode(wiz_out, self.product.barcode))
        todo_line = wiz_out.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_line.qty_picked, 3.0)
        self.assertEqual(todo_line.product_uom_qty, 3.0)
        self.assertEqual(todo_line.state, "done")

    def test_delivery_1step_totals_use_demand(self):
        # Mimics 41 HSQ 1-step warehouse (no move_orig_ids)
        self._create_quant(self.product, self.loc_stock, 2.0)
        delivery = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_out_1step.id,
                "location_id": self.loc_stock.id,
                "location_dest_id": self.loc_customer.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": 3.0,
                            "product_uom": self.uom_unit.id,
                            "location_id": self.loc_stock.id,
                            "location_dest_id": self.loc_customer.id,
                        }
                    )
                ],
            }
        )
        delivery.action_confirm()
        delivery.action_assign()
        wiz = self._open_scanner(delivery)
        todo_line = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_line.product_uom_qty, 3.0)
        wiz.product_id = self.product
        self.assertEqual(wiz.total_product_uom_qty, 3.0)

    # ------------------------------------------------------------------
    # Slice 4: Strict anti-overpick (scan, manual entry, +N, Force Done)
    # ------------------------------------------------------------------
    def test_pick_overpick_blocked_scan_manual_and_force_done(self):
        # Exact repro of DC/PICK/00178 (demand 2, 3 scans blocked)
        pick, _delivery = self._create_pick_and_delivery(demand_qty=2.0, stock_qty=10.0)
        wiz = self._open_scanner(pick)

        self.assertTrue(self._scan_barcode(wiz, self.product.barcode))
        self.assertTrue(self._scan_barcode(wiz, self.product.barcode))
        self.assertEqual(pick.move_ids._sum_ml_qty_picked(), 2.0)

        # 3rd scan must be blocked and NOT enable Force Done
        res3 = self._scan_barcode(wiz, self.product.barcode)
        self.assertFalse(res3)
        self.assertEqual(pick.move_ids._sum_ml_qty_picked(), 2.0)
        self.assertEqual(pick.move_ids.quantity, 2.0)
        self.assertFalse(wiz.visible_force_done)
        self.assertIn("Quantities scanned are higher than necessary.", wiz.message)

        # Manual entry above max (3.0) must be blocked
        wiz.manual_entry = True
        wiz.product_id = self.product
        wiz.location_id = self.loc_stock
        wiz.location_dest_id = self.loc_output
        wiz.product_qty = 3.0
        res_manual = wiz.action_confirm()
        self.assertFalse(res_manual)
        self.assertEqual(pick.move_ids._sum_ml_qty_picked(), 2.0)
        self.assertFalse(wiz.visible_force_done)

        # Direct action_force_done above max must also be blocked
        wiz.manual_entry = True
        wiz.product_id = self.product
        wiz.location_id = self.loc_stock
        wiz.location_dest_id = self.loc_output
        wiz.product_qty = 3.0
        res_force = wiz.action_force_done()
        self.assertFalse(res_force)
        self.assertEqual(pick.move_ids._sum_ml_qty_picked(), 2.0)
        self.assertEqual(pick.move_ids.product_uom_qty, 2.0)

        # Manual correction downwards (2 -> 1) MUST be allowed
        wiz.manual_entry = True
        wiz.product_id = self.product
        wiz.location_id = self.loc_stock
        wiz.location_dest_id = self.loc_output
        wiz.product_qty = 1.0
        res_down = wiz.action_confirm()
        self.assertTrue(res_down)
        self.assertEqual(pick.move_ids._sum_ml_qty_picked(), 1.0)

    def test_delivery_2step_overpick_blocked_and_protects_other_deliveries(self):
        # Exact repro of DC/OUT/00178 & DC/OUT/00168 stealing from DC/OUT/00158
        pick_a, delivery_a = self._create_pick_and_delivery(
            demand_qty=2.0, stock_qty=10.0
        )
        pick_b, delivery_b = self._create_pick_and_delivery(
            demand_qty=2.0, stock_qty=0.0
        )

        # Pick A prepares only 1 of 2; Pick B prepares 2 of 2
        wiz_pa = self._open_scanner(pick_a)
        self.assertTrue(self._scan_barcode(wiz_pa, self.product.barcode))
        pick_a.with_context(
            skip_backorder=True,
            picking_ids_not_to_backorder=pick_a.ids,
            skip_sms=True,
        ).button_validate()

        wiz_pb = self._open_scanner(pick_b)
        self.assertTrue(self._scan_barcode(wiz_pb, self.product.barcode))
        self.assertTrue(self._scan_barcode(wiz_pb, self.product.barcode))
        pick_b.with_context(
            skip_backorder=True,
            picking_ids_not_to_backorder=pick_b.ids,
            skip_sms=True,
        ).button_validate()

        # Verify total in Output is 3, Delivery A has 1, Delivery B has 2
        self.assertEqual(sum(delivery_a.move_line_ids.mapped("quantity")), 1.0)
        self.assertEqual(sum(delivery_b.move_line_ids.mapped("quantity")), 2.0)

        wiz_da = self._open_scanner(delivery_a)
        # +N button must only pick up to 1.0 (prepared), not 2.0 (demand)
        todo_a = wiz_da.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_a.product_uom_qty, 1.0)
        todo_a.operation_quantities()
        self.assertEqual(delivery_a.move_ids._sum_ml_qty_picked(), 1.0)

        # 2nd scan on Delivery A must be BLOCKED (prepared=1, demand=2)
        res_over = self._scan_barcode(wiz_da, self.product.barcode)
        self.assertFalse(res_over)
        self.assertEqual(delivery_a.move_ids._sum_ml_qty_picked(), 1.0)
        self.assertFalse(wiz_da.visible_force_done)

        # Manual entry 2.0 must be BLOCKED
        wiz_da.manual_entry = True
        wiz_da.product_id = self.product
        wiz_da.location_id = self.loc_output
        wiz_da.location_dest_id = self.loc_customer
        wiz_da.product_qty = 2.0
        self.assertFalse(wiz_da.action_confirm())
        self.assertEqual(delivery_a.move_ids._sum_ml_qty_picked(), 1.0)

        # Force done 2.0 must be BLOCKED
        wiz_da.manual_entry = True
        wiz_da.product_id = self.product
        wiz_da.location_id = self.loc_output
        wiz_da.location_dest_id = self.loc_customer
        wiz_da.product_qty = 2.0
        self.assertFalse(wiz_da.action_force_done())
        self.assertEqual(delivery_a.move_ids._sum_ml_qty_picked(), 1.0)

        # Delivery B's reservation must remain completely intact (2.0)
        delivery_b.invalidate_recordset()
        self.assertEqual(sum(delivery_b.move_line_ids.mapped("quantity")), 2.0)

    def test_delivery_1step_overpick_blocked(self):
        self._create_quant(self.product, self.loc_stock, 5.0)
        delivery = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_out_1step.id,
                "location_id": self.loc_stock.id,
                "location_dest_id": self.loc_customer.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": 2.0,
                            "product_uom": self.uom_unit.id,
                            "location_id": self.loc_stock.id,
                            "location_dest_id": self.loc_customer.id,
                        }
                    )
                ],
            }
        )
        delivery.action_confirm()
        delivery.action_assign()
        wiz = self._open_scanner(delivery)
        self.assertTrue(self._scan_barcode(wiz, self.product.barcode))
        self.assertTrue(self._scan_barcode(wiz, self.product.barcode))
        self.assertFalse(self._scan_barcode(wiz, self.product.barcode))
        self.assertEqual(delivery.move_ids._sum_ml_qty_picked(), 2.0)
        self.assertFalse(wiz.visible_force_done)

    def test_delivery_2step_backorder_sibling_deduction(self):
        # Pick prepares 3 of 5; Delivery 1 delivers 2 with backorder -> Delivery 2
        # target_qty must be 1 (3 - 2), not 3 again.
        pick, delivery = self._create_pick_and_delivery(demand_qty=5.0, stock_qty=10.0)
        wiz_pick = self._open_scanner(pick)
        for _ in range(3):
            self.assertTrue(self._scan_barcode(wiz_pick, self.product.barcode))
        pick.with_context(
            skip_backorder=True,
            picking_ids_not_to_backorder=pick.ids,
            skip_sms=True,
        ).button_validate()

        wiz_d1 = self._open_scanner(delivery)
        self.assertTrue(self._scan_barcode(wiz_d1, self.product.barcode))
        self.assertTrue(self._scan_barcode(wiz_d1, self.product.barcode))
        # Attach signed delivery slip required by stock_barcodes.button_validate
        self.env["ir.attachment"].create(
            {
                "name": f"{delivery.name}_signed_delivery_slip.pdf",
                "res_model": "stock.picking",
                "res_id": delivery.id,
                "raw": b"%PDF-1.4",
            }
        )
        # Validate Delivery 1 creating a backorder
        res = delivery.with_context(skip_sms=True).button_validate()
        if (
            isinstance(res, dict)
            and res.get("res_model") == "stock.backorder.confirmation"
        ):
            self.env[res["res_model"]].with_context(
                **res.get("context", {})
            ).create({}).process()
        self.assertEqual(delivery.state, "done")
        backorder = delivery.backorder_ids
        self.assertEqual(len(backorder), 1)
        backorder.action_assign()
        wiz_d2 = self._open_scanner(backorder)
        todo_d2 = wiz_d2.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_d2.product_uom_qty, 1.0)
        wiz_d2.product_id = self.product
        self.assertEqual(wiz_d2.total_product_uom_qty, 1.0)
        # Scanning 1 succeeds, scanning 2nd is blocked
        self.assertTrue(self._scan_barcode(wiz_d2, self.product.barcode))
        self.assertFalse(self._scan_barcode(wiz_d2, self.product.barcode))

    # ------------------------------------------------------------------
    # Edge cases from independent review
    # ------------------------------------------------------------------
    def test_multiline_manual_and_plus_n_completion_and_downward_edit(self):
        # Move of demand 5 with two lines in the same card:
        # line1 (qty=2, picked=2, done) + line2 (qty=3, picked=0, pending)
        quant = self._create_quant(self.product, self.loc_stock, 10.0)
        pick = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_pick.id,
                "location_id": self.loc_stock.id,
                "location_dest_id": self.loc_output.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": 5.0,
                            "product_uom": self.uom_unit.id,
                            "location_id": self.loc_stock.id,
                            "location_dest_id": self.loc_output.id,
                        }
                    )
                ],
            }
        )
        pick.action_confirm()
        pick.do_unreserve()
        move = pick.move_ids
        line1, line2 = self.env["stock.move.line"].create(
            [
                {
                    "picking_id": pick.id,
                    "move_id": move.id,
                    "product_id": self.product.id,
                    "product_uom_id": self.uom_unit.id,
                    "location_id": self.loc_stock.id,
                    "location_dest_id": self.loc_output.id,
                    "quantity": 2.0,
                    "qty_picked": 2.0,
                    "picked": True,
                },
                {
                    "picking_id": pick.id,
                    "move_id": move.id,
                    "product_id": self.product.id,
                    "product_uom_id": self.uom_unit.id,
                    "location_id": self.loc_stock.id,
                    "location_dest_id": self.loc_output.id,
                    "quantity": 3.0,
                },
            ]
        )
        line1.write({"qty_picked": 2.0})
        self.assertEqual(line1.barcode_scan_state, "done")
        self.assertEqual(line2.barcode_scan_state, "pending")

        wiz = self._open_scanner(pick)
        todo = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(len(todo), 1)
        self.assertEqual(todo.product_uom_qty, 5.0)
        self.assertEqual(todo.qty_picked, 2.0)

        # Clicking +N completes to 5.0 without false block or spurious extra line
        todo.operation_quantities()
        self.assertEqual(len(move.move_line_ids), 2)
        self.assertEqual(move._sum_ml_qty_picked(), 5.0)
        quant.invalidate_recordset()
        self.assertEqual(quant.reserved_quantity, 5.0)

        # Direct action_manual_entry() downward correction to 1.0 zeroes line2
        wiz.manual_entry = True
        wiz.product_id = self.product
        wiz.location_id = self.loc_stock
        wiz.location_dest_id = self.loc_output
        wiz.product_qty = 1.0
        wiz.action_manual_entry()
        line1.invalidate_recordset()
        line2.invalidate_recordset()
        self.assertEqual(move._sum_ml_qty_picked(), 1.0)
        self.assertEqual(line1.qty_picked, 1.0)
        self.assertEqual(line2.qty_picked, 0.0)
        self.assertFalse(line2.picked)

    def test_shared_pick_two_sibling_deliveries_capped_at_demand(self):
        # Pick prepares 5 -> feeds Delivery 1 (demand 3) and Delivery 2 (demand 2)
        self._create_quant(self.product, self.loc_stock, 10.0)
        pick = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_pick.id,
                "location_id": self.loc_stock.id,
                "location_dest_id": self.loc_output.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": 5.0,
                            "product_uom": self.uom_unit.id,
                            "location_id": self.loc_stock.id,
                            "location_dest_id": self.loc_output.id,
                        }
                    )
                ],
            }
        )
        del1 = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_out.id,
                "location_id": self.loc_output.id,
                "location_dest_id": self.loc_customer.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": 3.0,
                            "product_uom": self.uom_unit.id,
                            "location_id": self.loc_output.id,
                            "location_dest_id": self.loc_customer.id,
                            "move_orig_ids": [Command.link(pick.move_ids.id)],
                        }
                    )
                ],
            }
        )
        del2 = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_out.id,
                "location_id": self.loc_output.id,
                "location_dest_id": self.loc_customer.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": 2.0,
                            "product_uom": self.uom_unit.id,
                            "location_id": self.loc_output.id,
                            "location_dest_id": self.loc_customer.id,
                            "move_orig_ids": [Command.link(pick.move_ids.id)],
                        }
                    )
                ],
            }
        )
        pick.action_confirm()
        pick.action_assign()
        del1.action_confirm()
        del2.action_confirm()
        pick.move_line_ids.write({"qty_picked": 5.0})
        pick.with_context(skip_sms=True).button_validate()

        wiz1 = self._open_scanner(del1)
        todo1 = wiz1.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        # Capped at del1's demand (3.0), NOT the full Pick (5.0)
        self.assertEqual(todo1.product_uom_qty, 3.0)
        for _ in range(3):
            self.assertTrue(self._scan_barcode(wiz1, self.product.barcode))
        self.assertFalse(self._scan_barcode(wiz1, self.product.barcode))

    def test_partial_pick_with_backorder_updates_delivery(self):
        pick, delivery = self._create_pick_and_delivery(demand_qty=5.0, stock_qty=10.0)
        wiz_pick = self._open_scanner(pick)
        self.assertTrue(self._scan_barcode(wiz_pick, self.product.barcode))
        self.assertTrue(self._scan_barcode(wiz_pick, self.product.barcode))
        res = pick.with_context(skip_sms=True).button_validate()
        if (
            isinstance(res, dict)
            and res.get("res_model") == "stock.backorder.confirmation"
        ):
            self.env[res["res_model"]].with_context(
                **res.get("context", {})
            ).create({}).process()
        self.assertEqual(pick.state, "done")
        self.assertEqual(pick.move_ids.quantity, 2.0)
        self.assertEqual(len(pick.backorder_ids), 1)
        self.assertEqual(pick.backorder_ids.move_ids.product_uom_qty, 3.0)

        wiz_del = self._open_scanner(delivery)
        todo_del = wiz_del.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo_del.product_uom_qty, 2.0)

    def test_guided_mode_unreserved_scan_and_partial_stock_no_double_count(self):
        group_int = self.env["stock.barcodes.option.group"].search(
            [("code", "=", "INT")], limit=1
        )
        self.assertTrue(group_int)
        # Case A: Partial stock (demand 5, stock 3) in guided mode (show_pending_moves)
        pick, _del = self._create_pick_and_delivery(demand_qty=5.0, stock_qty=3.0)
        action = pick.action_barcode_scan(option_group=group_int)
        wiz = self.env["wiz.stock.barcodes.read.picking"].browse(action["res_id"])
        reserved_todo = wiz.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        extra_todo = wiz.todo_line_ids.filtered("is_extra_line")
        # 3 reserved + 2 extra = 5 total (no 5 + 2 = 7 double counting)
        self.assertEqual(reserved_todo.product_uom_qty, 3.0)
        self.assertEqual(extra_todo.product_uom_qty, 2.0)

        # Case B: Unreserved move (demand 5, 0 reserved) -> 1st scan stays pending
        pick2 = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.picking_type_pick.id,
                "location_id": self.loc_stock.id,
                "location_dest_id": self.loc_output.id,
                "move_ids": [
                    Command.create(
                        {
                            "name": self.product.name,
                            "product_id": self.product.id,
                            "product_uom_qty": 5.0,
                            "product_uom": self.uom_unit.id,
                            "location_id": self.loc_stock.id,
                            "location_dest_id": self.loc_output.id,
                        }
                    )
                ],
            }
        )
        pick2.action_confirm()
        pick2.do_unreserve()
        wiz2 = self._open_scanner(pick2)
        wiz2.product_id = self.product
        wiz2.location_id = self.loc_stock
        wiz2.location_dest_id = self.loc_output
        extra = wiz2.create_new_stock_move_line(pick2.move_ids, 1.0)
        self.assertNotEqual(extra.barcode_scan_state, "done_forced")
        wiz2.fill_todo_records()
        todo2 = wiz2.todo_line_ids.filtered(lambda t: not t.is_extra_line)
        self.assertEqual(todo2.qty_picked, 1.0)
        self.assertEqual(todo2.product_uom_qty, 5.0)
        self.assertEqual(todo2.state, "pending")

    def test_locked_picking_via_barcode_without_picking_type_code_blocks_overpick(self):
        pick, _del = self._create_pick_and_delivery(demand_qty=1.0, stock_qty=5.0)
        wiz = self.env["wiz.stock.barcodes.read.picking"].create(
            {
                "option_group_id": self.option_group_ope.id,
                "picking_mode": "picking",
                "display_menu": True,
            }
        )
        self.assertFalse(wiz.picking_type_code)
        wiz.barcode = pick.name
        self.assertTrue(wiz.process_barcode_picking_id())
        self.assertEqual(wiz.picking_id, pick)
        self.assertEqual(wiz.picking_type_code, "internal")
        self.assertTrue(wiz._is_overpick_blocked())
        wiz.location_id = self.loc_stock
        wiz.location_dest_id = self.loc_output
        wiz.action_show_step()
        self.assertTrue(self._scan_barcode(wiz, self.product.barcode))
        self.assertFalse(self._scan_barcode(wiz, self.product.barcode))
        self.assertFalse(wiz.visible_force_done)

    def test_overpick_rounding_with_dozen_uom(self):
        # Product base UoM = Units (rounding 1.0); Move UoM = Dozen (rounding 0.01).
        # Overpicking by 0.4 Dozen (= 4.8 Units) must be blocked!
        self._create_quant(self.product, self.loc_stock, 100.0)
        pick, _del = self._create_pick_and_delivery(
            demand_qty=1.0, stock_qty=0.0, uom=self.uom_dozen
        )
        wiz = self._open_scanner(pick)
        self.assertTrue(self._scan_barcode(wiz, self.product.barcode))
        wiz.manual_entry = True
        wiz.product_id = self.product
        wiz.location_id = self.loc_stock
        wiz.location_dest_id = self.loc_output
        wiz.product_qty = 1.4
        self.assertFalse(wiz.action_confirm())
        self.assertEqual(pick.move_ids._sum_ml_qty_picked(), 1.0)
        self.assertFalse(wiz.visible_force_done)
