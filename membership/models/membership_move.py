from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .membership_plan import WALLETS


class MembershipMove(models.Model):
    """The points ledger. Balances are always the sum of these lines."""

    _name = "membership.move"
    _description = "Membership Points Ledger"
    _order = "date desc, id desc"
    _rec_name = "note"

    date = fields.Datetime(default=fields.Datetime.now, required=True, readonly=True, index=True)
    member_id = fields.Many2one(
        "membership.member", string="Guest", required=True, readonly=True, index=True, ondelete="restrict"
    )
    company_id = fields.Many2one(related="member_id.company_id", store=True)
    wallet = fields.Selection(WALLETS, required=True, readonly=True, index=True)
    kind = fields.Selection(
        [
            ("deposit", "Deposit"),
            ("bonus", "Free Points"),
            ("spend", "Used in POS"),
            ("refund", "POS Refund"),
            ("expire", "Expired"),
            ("cancel", "Cancelled"),
        ],
        string="Type", required=True, readonly=True, index=True,
    )
    points = fields.Float(readonly=True, digits=(16, 2))
    used = fields.Float(
        string="Points Used", compute="_compute_used", store=True, digits=(16, 2),
        help="Points spent in a Point of Sale, minus refunds.",
    )
    visit_date = fields.Date(readonly=True, help="Business day of the visit.")
    pos_payment_id = fields.Many2one("pos.payment", readonly=True, index="btree_not_null", ondelete="restrict")
    pos_order_id = fields.Many2one("pos.order", string="POS Order", readonly=True, index="btree_not_null", ondelete="restrict")
    pos_session_id = fields.Many2one(related="pos_order_id.session_id", store=True, string="POS Session")
    pos_config_id = fields.Many2one(related="pos_order_id.config_id", store=True, string="Point of Sale")
    deposit_id = fields.Many2one("membership.deposit", readonly=True, index="btree_not_null", ondelete="restrict")
    membership_id = fields.Many2one("membership.subscription", readonly=True, ondelete="restrict")
    note = fields.Char(readonly=True)

    @api.depends("kind", "points")
    def _compute_used(self):
        for move in self:
            move.used = -move.points if move.kind in ("spend", "refund") else 0.0

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(_("Points history cannot be deleted. Cancel the deposit or refund the order instead."))
