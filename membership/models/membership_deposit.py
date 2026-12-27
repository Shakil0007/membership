from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class MembershipDeposit(models.Model):
    _name = "membership.deposit"
    _description = "Membership Deposit"
    _inherit = ["mail.thread"]
    _order = "id desc"

    name = fields.Char(string="Receipt No.", default="New", readonly=True, copy=False)
    member_id = fields.Many2one(
        "membership.member", string="Guest", required=True, readonly=True, index=True, ondelete="restrict"
    )
    company_id = fields.Many2one(related="member_id.company_id", store=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    kind = fields.Selection(
        [("black", "Black Card"), ("ascend", "Ascend Membership"), ("regular", "Regular Deposit")],
        string="For", required=True, readonly=True,
    )
    date = fields.Date(default=fields.Date.context_today, required=True, readonly=True)
    amount = fields.Monetary(string="Taka Received", readonly=True)
    points = fields.Float(string="Points Given", readonly=True)
    journal_id = fields.Many2one("account.journal", string="Paid By", required=True, readonly=True)
    reference = fields.Char(string="Payment Reference", readonly=True)
    term_id = fields.Many2one("membership.plan.term", string="Duration", readonly=True, ondelete="set null")
    membership_id = fields.Many2one("membership.subscription", readonly=True)
    state = fields.Selection(
        [("done", "Received"), ("cancelled", "Cancelled")], default="done", readonly=True, tracking=True
    )
    move_id = fields.Many2one("account.move", string="Journal Entry", readonly=True)
    user_id = fields.Many2one("res.users", string="Taken By", default=lambda self: self.env.user, readonly=True)

    @api.model
    def _receive(self, member, kind, journal, amount=0, term=None, reference=None):
        """Take a payment: points, card and accounting in one step.

        The caller checks the user's rights; everything here is one transaction,
        so a guest can never end up with points and no journal entry.
        """
        member = member.sudo()
        member._lock()
        company = member.company_id
        if member.blocked:
            raise UserError(_("This guest is blocked."))
        if not company.membership_journal_id:
            raise UserError(_("Membership is not set up for %s yet. Open Membership > Settings and press Run Setup.", company.name))
        if journal.type not in ("cash", "bank") or journal.company_id != company:
            raise UserError(_("Choose a cash or bank journal of %s.", company.name))

        plan = member._plan(kind)
        membership = self.env["membership.subscription"].sudo()
        bonus = 0
        if kind == "regular":
            if amount <= 0:
                raise UserError(_("Enter the amount the guest is paying."))
            amount = company.currency_id.round(amount)
            points = amount
            credits = [(company.membership_regular_account_id, -points)]
        elif kind == "black":
            if member.black_state != "none":
                raise UserError(_("%s already had a Black Card. It is offered once per guest.", member.display_name))
            amount, points = plan.price, plan.points
            bonus = points - amount
            credits = [(company.membership_black_account_id, -points)]
        else:
            if not term or term.plan_id != plan:
                raise UserError(_("Choose how many years the membership is for."))
            membership = member._open_membership()
            if membership.state == "active":
                raise UserError(_("%s already has an active Ascend membership.", member.display_name))
            amount = term.price
            bonus = member._carry_points()
            points = term.points + bonus
            # The fee first covers the points it buys; the rest is earned monthly.
            covered = min(term.points, amount)
            bonus += term.points - covered
            deferred = amount - covered
            credits = [
                (company.membership_ascend_account_id, -points),
                (company.membership_deferred_account_id, -deferred),
            ]
            membership = membership or membership.create({"member_id": member.id})
            membership._activate(term, amount, deferred, points)

        deposit = self.sudo().create({
            "name": self.env["ir.sequence"].sudo().next_by_code("membership.deposit") or "New",
            "member_id": member.id,
            "kind": kind,
            "amount": amount,
            "points": points,
            "journal_id": journal.id,
            "reference": reference,
            "term_id": term.id if term else False,
            "membership_id": membership.id,
        })
        # A negative bonus (points cheaper than money) is not promotion: earn it as income.
        promo = company.membership_promo_account_id if bonus >= 0 else company.membership_breakage_account_id
        deposit.move_id = company._membership_post(
            f"{deposit.name} - {member.display_name}",
            [(deposit._money_account(), amount), (promo, bonus), *credits],
            member.partner_id,
        )
        member._add_points(
            kind, "deposit", points, deposit_id=deposit.id, membership_id=membership.id, note=deposit.name
        )
        if kind == "black":
            member.black_state = "active"
        return deposit

    def _money_account(self):
        """Cash goes to the cash account; bank money waits in the outstanding
        account until it is matched with the bank statement."""
        journal = self.journal_id
        if journal.type == "cash":
            return journal.default_account_id
        line = journal.inbound_payment_method_line_ids.filtered("payment_account_id")[:1]
        return (
            line.payment_account_id
            or self.env["pos.payment.method"]._get_default_outstanding_account(self.company_id)
            or journal.default_account_id
        )

    def action_cancel(self):
        if not self.env.user.has_group("membership.group_manager"):
            raise AccessError(_("Only a Membership Manager can cancel a deposit."))
        for deposit in self.sudo():
            member = deposit.member_id
            member._lock()
            if deposit.state == "cancelled":
                raise UserError(_("This deposit is already cancelled."))
            if member._balance(deposit.kind) < deposit.points:
                raise UserError(_("The guest has already used some of these points, so this deposit cannot be cancelled."))
            if deposit.membership_id.earned_amount:
                raise UserError(_("Part of this membership fee is already earned. Please ask Accounts to handle it."))
            deposit.move_id._reverse_moves(
                [{"ref": _("Cancelled: %s", deposit.name), "date": fields.Date.context_today(self)}], cancel=True
            )
            member._add_points(
                deposit.kind, "cancel", -deposit.points, deposit_id=deposit.id, note=_("Cancelled: %s", deposit.name)
            )
            if deposit.kind == "black":
                member.black_state = "none"
            deposit.membership_id.state = "cancelled"
            deposit.state = "cancelled"

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(_("A deposit cannot be deleted. Cancel it instead."))
