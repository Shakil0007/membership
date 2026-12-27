from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .membership_plan import WALLETS


class PosPaymentMethod(models.Model):
    _inherit = "pos.payment.method"

    membership_wallet = fields.Selection(
        WALLETS, string="Membership Wallet", copy=False,
        help="Payments with this method take points from the guest's Membership wallet.",
    )

    @api.model
    def _load_pos_data_fields(self, config):
        return super()._load_pos_data_fields(config) + ["membership_wallet"]


class PosPayment(models.Model):
    _inherit = "pos.payment"

    membership_move_ids = fields.One2many("membership.move", "pos_payment_id")

    def write(self, vals):
        if {"amount", "payment_method_id"} & set(vals):
            for payment in self.filtered("membership_move_ids"):
                method_changed = vals.get("payment_method_id", payment.payment_method_id.id) != payment.payment_method_id.id
                if method_changed or vals.get("amount", payment.amount) != payment.amount:
                    raise UserError(_("Membership points were already taken for this payment. Refund the order instead."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_membership(self):
        if self.membership_move_ids:
            raise UserError(_("Membership points were already taken for this payment. Refund the order instead."))


class PosOrder(models.Model):
    _inherit = "pos.order"

    def _process_saved_order(self, draft):
        order_id = super()._process_saved_order(draft)
        if not draft and self.state != "cancel":
            self._membership_take_points()
        return order_id

    def _membership_take_points(self):
        """Move points for each Membership payment of a paid order.

        This runs in the same transaction as the order. When the guest does not
        have enough points it raises, so the order is not saved as paid.
        """
        self.ensure_one()
        payments = self.payment_ids.filtered(
            lambda p: p.payment_method_id.membership_wallet and not p.membership_move_ids and p.amount
        )
        if not payments:
            return
        member = self.env["membership.member"].sudo()._find_by_partner(self.partner_id, self.company_id)
        if not member:
            raise UserError(_("Scan the guest's Membership card before paying with points."))
        member._lock()
        for payment in payments:
            wallet = payment.payment_method_id.membership_wallet
            visit_date = member._business_date()
            if payment.amount > 0:
                member._check_can_use(wallet, payment.amount, self.config_id)
                kind = "spend"
            else:
                kind = "refund"
                # A refund belongs to the visit on which the points were used.
                original = self.refunded_order_id.sudo().payment_ids.membership_move_ids.filtered(
                    lambda m: m.wallet == wallet and m.member_id == member
                )[:1]
                if not original:
                    raise UserError(_("Only points that were used on the original order can be refunded."))
                visit_date = original.visit_date
            member._add_points(
                wallet, kind, -payment.amount, pos_payment_id=payment.id, pos_order_id=self.id,
                visit_date=visit_date, note=self.name,
            )
        member._after_consumption()


class PosSession(models.Model):
    _inherit = "pos.session"

    membership_move_ids = fields.One2many("membership.move", "pos_session_id")
    membership_used = fields.Float(string="Membership Points Used", compute="_compute_membership_used")

    @api.depends("membership_move_ids.used")
    def _compute_membership_used(self):
        for session in self:
            session.membership_used = sum(session.sudo().membership_move_ids.mapped("used"))

    def action_membership_report(self):
        return self.env.ref("membership.action_report_pos_closing").report_action(self)

    def _membership_report_data(self):
        """Lines for the closing report: one row per guest and wallet."""
        self.ensure_one()
        rows = {}
        for move in self.sudo().membership_move_ids.sorted("id"):
            row = rows.setdefault((move.member_id, move.wallet), {"used": 0, "orders": self.env["pos.order"]})
            row["used"] += move.used
            row["orders"] |= move.pos_order_id
        names = dict(WALLETS)
        lines = [
            {
                "guest": member.partner_id.name,
                "code": member.code_short,
                "wallet": names[wallet],
                "wallet_key": wallet,
                "orders": ", ".join(row["orders"].mapped("name")),
                "count": len(row["orders"]),
                "used": row["used"],
                "left": member._balance(wallet),
            }
            for (member, wallet), row in rows.items()
        ]
        lines.sort(key=lambda line: (line["guest"] or "", line["wallet"]))
        totals = [
            {"wallet": name, "used": sum(li["used"] for li in lines if li["wallet_key"] == key),
             "guests": len({li["code"] for li in lines if li["wallet_key"] == key})}
            for key, name in WALLETS
        ]
        return {"lines": lines, "totals": totals, "used": sum(li["used"] for li in lines)}


class MembershipMemberPos(models.Model):
    """What the Point of Sale screen may ask about a guest."""

    _inherit = "membership.member"

    @api.model
    def pos_lookup(self, config_id, code=None, partner_id=None, term=None):
        self._check_pos()
        config = self.env["pos.config"].sudo().browse(config_id)
        Member = self.sudo()
        if term:
            found = Member.search([
                ("company_id", "=", config.company_id.id), ("blocked", "=", False),
                "|", ("partner_id.name", "ilike", term), ("partner_id.phone", "ilike", term),
            ], limit=8)
            return [
                {"partner_id": m.partner_id.id, "name": m.partner_id.name, "phone": m.partner_id.phone or "", "level": m.level_name}
                for m in found
            ]
        if code:
            member = Member._find_by_code(code)
        else:
            member = Member._find_by_partner(self.env["res.partner"].browse(partner_id), config.company_id)
        if not member or member.company_id != config.company_id:
            return {"error": _("This is not a Membership card.")}
        if member.blocked:
            return {"error": _("This card is blocked. Please call a manager.")}
        return member._pos_info(config)

    @api.model
    def pos_check(self, config_id, partner_id, payments):
        """Last check before the order is validated. Returns a message or False."""
        self._check_pos()
        config = self.env["pos.config"].sudo().browse(config_id)
        member = self.sudo()._find_by_partner(self.env["res.partner"].browse(partner_id), config.company_id)
        if not member:
            return _("Scan the guest's Membership card before paying with points.")
        totals = {}
        for payment in payments:
            if payment["amount"] > 0:
                totals[payment["wallet"]] = totals.get(payment["wallet"], 0) + payment["amount"]
        for wallet, amount in totals.items():
            try:
                member._check_can_use(wallet, amount, config)
            except UserError as error:
                return str(error)
        return False

    def _pos_info(self, config):
        self.ensure_one()
        wallets = []
        for wallet, name in WALLETS:
            available, reason = self._available(wallet, config)
            balance = self._balance(wallet)
            if balance or wallet == "regular":
                wallets.append({
                    "key": wallet, "name": name, "balance": balance, "available": available, "reason": reason,
                })
        return {
            "partner_id": self.partner_id.id,
            "name": self.partner_id.name,
            "level": self.level,
            "level_name": self.level_name,
            "code_short": self.code_short,
            "photo": f"/web/image/membership.member/{self.id}/photo",
            "discount": self._discount(config),
            "wallets": wallets,
            "visits": self._visit_text(),
        }

    def _check_pos(self):
        if not self.env.user.has_group("point_of_sale.group_pos_user"):
            raise AccessError(_("Only Point of Sale users can do this."))
