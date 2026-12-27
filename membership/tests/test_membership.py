from datetime import timedelta
from uuid import uuid4

from dateutil.relativedelta import relativedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.point_of_sale.tests.common import TestPoSCommon


@tagged("post_install", "-at_install")
class TestMembership(TestPoSCommon, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref("membership.group_manager")
        cls.company.membership_setup()
        cls.config = cls.bar = cls.basic_config
        cls.bar.name = "Bar"
        Plan = cls.env["membership.plan"]
        cls.black, cls.ascend, cls.regular = (Plan._get(k, cls.company) for k in ("black", "ascend", "regular"))
        cls.ascend.outlet_ids = [Command.clear(), Command.create({"pos_config_id": cls.bar.id, "discount": 10})]
        cls.black.outlet_ids = [Command.clear()]
        cls.door = cls.env["membership.door"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.cash = cls.env["account.journal"].create({"name": "Reception cash", "code": "RCSH", "type": "cash"})
        cls.product = cls.env["product.product"].create({
            "name": "Mocktail", "list_price": 1, "taxes_id": False, "available_in_pos": True, "type": "service",
        })
        cls.guest = cls.env["membership.member"].create({
            "partner_id": cls.env["res.partner"].create({"name": "Nadia <Rahman>", "phone": "01700000001"}).id,
        })
        cls.methods = {m.membership_wallet: m for m in cls.env["pos.payment.method"].search(
            [("company_id", "=", cls.company.id), ("membership_wallet", "!=", False)]
        )}

    # ---------------------------------------------------------------- helpers
    def _receive(self, kind, amount=0, years=None):
        term = self.ascend.term_ids.filtered(lambda t: t.years == years)
        return self.env["membership.deposit"]._receive(self.guest, kind, self.cash, amount=amount, term=term)

    def _order(self, amount, wallet, partner=None, refund_of=None):
        session = self.pos_session
        qty = -amount if refund_of else amount
        paid = -amount if refund_of else amount
        line = {
            "qty": qty, "price_unit": 1, "product_id": self.product.id, "price_subtotal": paid,
            "price_subtotal_incl": paid, "tax_ids": [], "uuid": str(uuid4()),
        }
        if refund_of:
            line["refunded_orderline_id"] = refund_of.lines[0].id
        data = {
            "amount_paid": paid, "amount_return": 0, "amount_tax": 0, "amount_total": paid,
            "company_id": self.company.id, "date_order": fields.Datetime.to_string(fields.Datetime.now()),
            "lines": [Command.create(line)],
            "payment_ids": [Command.create({
                "amount": paid, "name": fields.Datetime.now(), "payment_method_id": self.methods[wallet].id,
                "uuid": str(uuid4()),
            })],
            "partner_id": (partner or self.guest.partner_id).id, "pricelist_id": self.pricelist.id,
            "session_id": session.id, "sequence_number": 1, "user_id": self.env.uid, "uuid": str(uuid4()),
            "state": "paid", "to_invoice": False,
        }
        result = self.env["pos.order"].sync_from_ui([data])
        return self.env["pos.order"].browse(result["pos.order"][-1]["id"])

    def _next_day(self):
        """Move all visits one day back, as if a day had passed."""
        self.env.flush_all()
        self.env.cr.execute("UPDATE membership_move SET visit_date = visit_date - 1 WHERE visit_date IS NOT NULL")
        self.env.invalidate_all()

    def _balance(self, field):
        lines = self.env["account.move.line"].search([
            ("account_id", "=", self.company[field].id), ("parent_state", "=", "posted"),
        ])
        return sum(lines.mapped("balance"))

    def _assert_books_match_points(self):
        """The accounts must always say the same as the wallets."""
        for wallet in ("black", "ascend", "regular"):
            points = sum(self.env["membership.move"].search([("wallet", "=", wallet), ("company_id", "=", self.company.id)]).mapped("points"))
            self.assertAlmostEqual(-self._balance(f"membership_{wallet}_account_id"), points, msg=wallet)

    # ------------------------------------------------------------------ tests
    def test_black_card_deposit(self):
        deposit = self._receive("black")
        self.assertEqual((deposit.amount, self.guest.black_points, self.guest.level), (10000, 15000, "black"))
        self.assertEqual(self._balance("membership_promo_account_id"), 5000)
        self._assert_books_match_points()
        with self.assertRaisesRegex(UserError, "once per guest"):
            self._receive("black")

    def test_black_card_three_visits_then_ascend(self):
        self._receive("black")
        self.open_new_session()
        with self.assertRaisesRegex(UserError, "5,000.00 points can be used now"), self.env.cr.savepoint():
            self._order(5001, "black")
        self._order(3000, "black")
        self._order(2000, "black")
        with self.assertRaisesRegex(UserError, "Today's 5,000 points are used"), self.env.cr.savepoint():
            self._order(1, "black")
        self.assertEqual(self.guest.visits_used, 1)
        self._next_day()
        self._order(5000, "black")
        self.assertEqual(self.guest.black_state, "active")
        self._next_day()
        self._order(4000, "black")
        self.assertEqual((self.guest.black_state, self.guest.ready_for_ascend), ("finished", True))
        # The third visit is still running: the rest can be used tonight.
        self.assertEqual(self.guest._available("black", self.bar)[0], 1000)
        self._next_day()
        self.assertEqual(self.guest._available("black", self.bar)[0], 0)

        self._receive("ascend", years=3)
        self.assertEqual(self.guest.level, "ascend")
        self.assertEqual(self.guest.ascend_points, 55000)  # 50,000 + 5,000 from the Black Card
        self.assertEqual(self.guest.active_membership_id.years, 3)
        self.assertEqual(self._balance("membership_deferred_account_id"), -450000)

        self.pos_session.close_session_from_ui()
        self.env["membership.subscription"].sudo()._cron_daily()
        self.assertEqual(self.guest.black_points, 0)  # the unused 1,000 lapsed
        self.assertEqual(self._balance("membership_breakage_account_id"), -1000)
        self._assert_books_match_points()

    def test_ascend_can_start_free(self):
        self.ascend.auto_activate = True
        self.black.visits = 1
        self._receive("black")
        self.open_new_session()
        self._order(5000, "black")
        self.assertEqual((self.guest.level, self.guest.ascend_points), ("ascend", 55000))
        self.pos_session.close_session_from_ui()
        self._assert_books_match_points()

    def test_regular_wallet_has_no_limit(self):
        for _i in range(3):
            self._receive("regular", 200000)
        self.open_new_session()
        self._order(450000, "regular")
        self.assertEqual(self.guest.regular_points, 150000)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._order(150001, "regular")
        self.pos_session.close_session_from_ui()
        self._assert_books_match_points()

    def test_refund_gives_points_back(self):
        self._receive("black")
        self.open_new_session()
        order = self._order(5000, "black")
        self._next_day()
        self._order(5000, "black", refund_of=order)
        self.assertEqual((self.guest.black_points, self.guest.visits_used), (15000, 0))
        self.pos_session.close_session_from_ui()
        self._assert_books_match_points()

    def test_same_order_is_never_charged_twice(self):
        self._receive("regular", 1000)
        self.open_new_session()
        order = self._order(400, "regular")
        order._membership_take_points()
        self.assertEqual(self.guest.regular_points, 600)

    def test_wallet_only_where_allowed(self):
        cafe = self.bar.copy({"name": "Cafe"})
        self._receive("black")
        self.black.outlet_ids = [Command.create({"pos_config_id": self.bar.id})]
        self.assertEqual(self.guest._available("black", self.bar)[0], 5000)
        self.assertEqual(self.guest._available("black", cafe)[0], 0)

    def test_guest_without_card_cannot_pay(self):
        self.open_new_session()
        with self.assertRaisesRegex(UserError, "Scan the guest's Membership card"), self.env.cr.savepoint():
            self._order(10, "regular", partner=self.customer)

    def test_membership_fee_and_expiry(self):
        self._receive("ascend", years=1)
        membership = self.guest.active_membership_id.sudo()
        membership.start_date = fields.Date.today() - relativedelta(months=6)
        self.env["membership.subscription"].sudo()._cron_daily()
        self.assertEqual(self._balance("membership_income_account_id"), -225000)
        membership.end_date = fields.Date.today() - timedelta(days=1)
        self.env["membership.subscription"].sudo()._cron_daily()
        self.assertEqual((membership.state, self.guest.level, self.guest.ascend_points), ("expired", "regular", 0))
        self.assertEqual(self._balance("membership_deferred_account_id"), 0)
        self._assert_books_match_points()

    def test_cancel_deposit(self):
        deposit = self._receive("black")
        deposit.action_cancel()
        self.assertEqual((self.guest.total_points, self.guest.black_state), (0, "none"))
        self._assert_books_match_points()
        deposit = self._receive("regular", 500)
        self.open_new_session()
        self._order(100, "regular")
        with self.assertRaisesRegex(UserError, "already used"):
            deposit.action_cancel()

    def test_entry(self):
        scan = self.env["membership.entry"].gate_scan
        self.assertFalse(scan(self.guest.code, self.door.id)["allowed"])
        self._receive("regular", 100)
        self.assertTrue(scan(self.guest.code.lower(), self.door.id)["allowed"])
        self.guest.blocked = True
        self.assertFalse(scan(self.guest.code, self.door.id)["allowed"])
        self.assertEqual(scan("MB" + "2" * 14, self.door.id)["title"], "Card not found")
        self.assertEqual(self.env["membership.entry"].search_count([("member_id", "=", self.guest.id)]), 3)

    def test_code_is_unique_and_stays(self):
        code = self.guest.code
        self._receive("regular", 100)
        self.assertEqual(self.guest.code, code)
        others = self.env["membership.member"].create([
            {"partner_id": self.env["res.partner"].create({"name": f"G{i}"}).id} for i in range(20)
        ])
        self.assertEqual(len(set((others | self.guest).mapped("code"))), 21)
        self.guest.action_replace_card()
        self.assertFalse(self.env["membership.member"]._find_by_code(code))

    def test_card_shows_live_points(self):
        self._receive("regular", 1234)
        self.assertIn("1,234", self.guest._card_svg("back"))
        self.assertNotIn("1,234", self.guest._card_svg("back", live=False))
        self.assertIn("Nadia &lt;Rahman&gt;", self.guest._card_svg("front"))

    def test_rights(self):
        reception = new_test_user(self.env, "pp_desk", groups="membership.group_reception", company_id=self.company.id)
        gate = new_test_user(self.env, "pp_gate", groups="membership.group_gate", company_id=self.company.id)
        desk = self.env["membership.member"].with_user(reception)
        guest = desk.browse(desk.desk_create_guest("Karim", "01800000002"))
        guest.desk_receive("regular", self.cash.id, amount=700)
        self.assertEqual(guest.sudo().regular_points, 700)
        for vals in ({"regular_points": 9999}, {"black_state": "active"}, {"blocked": True}):
            with self.assertRaises(AccessError):
                guest.write(vals)
        with self.assertRaises(AccessError):
            guest.sudo().deposit_ids.with_user(reception).action_cancel()
        with self.assertRaises(AccessError):
            self.env["membership.move"].with_user(reception).create({"member_id": guest.id, "wallet": "regular", "kind": "bonus", "points": 5})
        self.assertTrue(self.env["membership.entry"].with_user(gate).gate_doors())
        with self.assertRaises(AccessError):
            self.env["membership.member"].with_user(gate).desk_init()
        with self.assertRaises(AccessError):
            self.env["membership.member"].with_user(gate).pos_lookup(self.bar.id, code=self.guest.code)

    def test_closing_report(self):
        self._receive("black")
        self._receive("regular", 1000)
        self.open_new_session()
        self._order(3000, "black")
        self._order(400, "regular")
        data = self.pos_session._membership_report_data()
        self.assertEqual([(li["wallet"], li["used"]) for li in data["lines"]], [("Black Card", 3000), ("Regular Wallet", 400)])
        self.assertEqual(data["used"], 3400)
        html = self.env["ir.actions.report"]._render_qweb_html("membership.report_pos_closing", self.pos_session.ids)[0]
        self.assertIn(b"3,000.00", html)

    def test_card_page(self):
        self._receive("regular", 4321)
        page = self.url_open(f"/membership/card/{self.guest.access_token}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("4,321", page.text)
        self.assertEqual(self.url_open("/membership/card/" + "x" * 32).status_code, 404)

    def test_setup_twice_changes_nothing(self):
        before = self.env["account.account"].search_count([]), self.env["membership.plan"].search_count([])
        self.company.membership_setup()
        self.assertEqual(before, (self.env["account.account"].search_count([]), self.env["membership.plan"].search_count([])))
