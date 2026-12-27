from odoo import api, fields, models

WALLETS = [
    ("black", "Black Card"),
    ("ascend", "Ascend"),
    ("regular", "Regular Wallet"),
]


class MembershipPlan(models.Model):
    """One record per wallet: every business rule a manager may change."""

    _name = "membership.plan"
    _description = "Membership Plan"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection(WALLETS, required=True, readonly=True)
    company_id = fields.Many2one(
        "res.company", required=True, readonly=True, default=lambda self: self.env.company
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    description = fields.Char(help="Short text shown on the guest's card page.")

    # Black Card
    price = fields.Monetary(help="Taka the guest pays for the card.")
    points = fields.Float(help="Points the guest receives.")
    visits = fields.Integer(default=3, help="How many visits the points can be used on.")
    visit_limit = fields.Float(
        string="Points per Visit", help="Most points that can be used on one visit."
    )
    carry_points = fields.Float(
        string="Points Added to Ascend",
        help="Points added to the Ascend wallet when a finished Black Card guest activates Ascend.",
    )

    # Ascend
    term_ids = fields.One2many("membership.plan.term", "plan_id", string="Duration Options")
    auto_activate = fields.Boolean(
        string="Activate Without Payment",
        help="On: Ascend starts by itself, free of charge, after the last Black Card visit.\n"
        "Off: Ascend is prepared automatically and starts when reception takes the payment.",
    )

    # Where and what
    outlet_ids = fields.One2many(
        "membership.plan.outlet", "plan_id", string="Points of Sale",
        help="Leave empty to accept this wallet in every Point of Sale, without a discount.",
    )
    door_ids = fields.Many2many("membership.door", string="Entry & Floors")

    _kind_company_unique = models.Constraint(
        "UNIQUE(kind, company_id)", "There is already a plan of this kind for this company."
    )

    @api.model
    def _get(self, kind, company):
        return self.sudo().search(
            [("kind", "=", kind), ("company_id", "=", company.id)], limit=1
        )

    def _accepts(self, config):
        """Can this wallet be used to pay in the given Point of Sale?"""
        self.ensure_one()
        if not self.outlet_ids:
            return True
        return bool(self.outlet_ids.filtered(lambda o: o.pos_config_id == config and o.can_pay))

    def _discount(self, config):
        self.ensure_one()
        return self.outlet_ids.filtered(lambda o: o.pos_config_id == config)[:1].discount


class MembershipPlanTerm(models.Model):
    _name = "membership.plan.term"
    _description = "Membership Duration"
    _order = "years"

    plan_id = fields.Many2one("membership.plan", required=True, ondelete="cascade", index=True)
    currency_id = fields.Many2one(related="plan_id.currency_id")
    years = fields.Integer(required=True, default=1)
    price = fields.Monetary(required=True)
    points = fields.Float(required=True)

    _years_positive = models.Constraint("CHECK(years > 0)", "The duration must be at least one year.")
    _amounts = models.Constraint(
        "CHECK(price >= 0 AND points >= 0)", "Price and points cannot be negative."
    )

    @api.depends("years")
    def _compute_display_name(self):
        for term in self:
            term.display_name = self.env._("%s year", term.years) if term.years == 1 else self.env._("%s years", term.years)


class MembershipPlanOutlet(models.Model):
    _name = "membership.plan.outlet"
    _description = "Membership Rule per Point of Sale"

    plan_id = fields.Many2one("membership.plan", required=True, ondelete="cascade", index=True)
    pos_config_id = fields.Many2one(
        "pos.config", string="Point of Sale", required=True, ondelete="cascade"
    )
    can_pay = fields.Boolean(string="Pay with Points", default=True)
    discount = fields.Float(string="Discount (%)")

    _config_unique = models.Constraint(
        "UNIQUE(plan_id, pos_config_id)", "This Point of Sale is already in the list."
    )
    _discount_range = models.Constraint(
        "CHECK(discount >= 0 AND discount <= 100)", "The discount must be between 0 and 100."
    )


class MembershipDoor(models.Model):
    _name = "membership.door"
    _description = "Membership Entry Point"
    _order = "sequence, id"

    name = fields.Char(required=True, help="For example: Main entrance")
    floor = fields.Char(help="For example: 2nd floor")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    plan_ids = fields.Many2many("membership.plan", string="Who Can Enter")

    @api.depends("name", "floor")
    def _compute_display_name(self):
        for door in self:
            door.display_name = f"{door.name} · {door.floor}" if door.floor else door.name
