from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models


class MembershipSubscription(models.Model):
    _name = "membership.subscription"
    _description = "Ascend Membership"
    _inherit = ["mail.thread"]
    _order = "id desc"
    _rec_name = "member_id"

    member_id = fields.Many2one(
        "membership.member", string="Guest", required=True, readonly=True, ondelete="restrict", index=True
    )
    company_id = fields.Many2one(related="member_id.company_id", store=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    state = fields.Selection(
        [
            ("ready", "Ready to Activate"),
            ("active", "Active"),
            ("expired", "Expired"),
            ("cancelled", "Cancelled"),
        ],
        default="ready", required=True, readonly=True, tracking=True, index=True,
    )
    from_black = fields.Boolean(string="From Black Card", readonly=True)
    years = fields.Integer(readonly=True, tracking=True)
    price = fields.Monetary(string="Fee Paid", readonly=True)
    points = fields.Float(string="Points Given", readonly=True)
    start_date = fields.Date(readonly=True)
    end_date = fields.Date(readonly=True, tracking=True)
    deferred_amount = fields.Monetary(string="Fee to Earn Over Time", readonly=True)
    earned_amount = fields.Monetary(string="Fee Earned So Far", readonly=True)

    _one_open = models.UniqueIndex(
        "(member_id) WHERE state IN ('ready', 'active')",
        "This guest already has an Ascend membership.",
    )

    def _activate(self, term, price, deferred, points):
        self.ensure_one()
        today = fields.Date.context_today(self)
        self.write({
            "state": "active",
            "years": term.years,
            "price": price,
            "deferred_amount": deferred,
            "points": points,
            "start_date": today,
            "end_date": today + relativedelta(years=term.years, days=-1),
        })

    def _activate_free(self):
        """Used when the plan is set to "Activate Without Payment"."""
        self.ensure_one()
        member, company = self.member_id, self.company_id
        term = member._plan("ascend").term_ids[:1]
        points = term.points + member._carry_points()
        self._activate(term, 0, 0, points)
        member._add_points("ascend", "bonus", points, membership_id=self.id, note=_("Ascend welcome points"))
        company._membership_post(
            _("Ascend welcome points - %s", member.display_name),
            [(company.membership_promo_account_id, points), (company.membership_ascend_account_id, -points)],
            member.partner_id,
        )

    def _earn_fees(self, final=False):
        """Move the part of the fee that is earned by now to income."""
        today = fields.Date.context_today(self)
        for membership in self:
            if not membership.deferred_amount:
                continue
            months = membership.years * 12
            delta = relativedelta(today, membership.start_date)
            passed = months if final else min(delta.years * 12 + delta.months, months)
            target = membership.currency_id.round(membership.deferred_amount * passed / months)
            amount = target - membership.earned_amount
            if membership.currency_id.compare_amounts(amount, 0) <= 0:
                continue
            company = membership.company_id
            company._membership_post(
                _("Ascend fee earned - %s", membership.member_id.display_name),
                [(company.membership_deferred_account_id, amount), (company.membership_income_account_id, -amount)],
                membership.member_id.partner_id,
            )
            membership.earned_amount = target

    @api.model
    def _cron_daily(self):
        today = fields.Date.context_today(self)
        active = self.search([("state", "=", "active")])
        ended = active.filtered(lambda m: m.end_date < today)
        (active - ended)._earn_fees()
        ended._earn_fees(final=True)
        for membership in ended:
            membership.member_id._expire_wallet("ascend", _("Ascend membership ended"))
            membership.state = "expired"

        # Finished Black Cards: what was left after the last visit lapses.
        finished = self.env["membership.member"].search([("black_state", "=", "finished")])
        for member in finished:
            if member._last_black_visit() != member._business_date():
                member._expire_wallet("black", _("Black Card finished"))
