from odoo import Command, api, fields, models

# field name: (code, name, account type)
ACCOUNTS = {
    "membership_black_account_id": ("218101", "Membership: Black Card Points", "liability_current"),
    "membership_ascend_account_id": ("218102", "Membership: Ascend Points", "liability_current"),
    "membership_regular_account_id": ("218103", "Membership: Regular Wallet", "liability_current"),
    "membership_deferred_account_id": ("218104", "Membership: Ascend Fees Not Yet Earned", "liability_current"),
    "membership_income_account_id": ("418101", "Membership: Ascend Membership Income", "income"),
    "membership_breakage_account_id": ("418102", "Membership: Expired Points Income", "income_other"),
    "membership_promo_account_id": ("618101", "Membership: Free Points Given", "expense"),
}
METHODS = [("black", "Black Card Points"), ("ascend", "Ascend Points"), ("regular", "Regular Wallet")]


class ResCompany(models.Model):
    _inherit = "res.company"

    membership_black_account_id = fields.Many2one("account.account", string="Black Card Points")
    membership_ascend_account_id = fields.Many2one("account.account", string="Ascend Points")
    membership_regular_account_id = fields.Many2one("account.account", string="Regular Wallet")
    membership_deferred_account_id = fields.Many2one("account.account", string="Ascend Fees Not Yet Earned")
    membership_income_account_id = fields.Many2one("account.account", string="Ascend Membership Income")
    membership_breakage_account_id = fields.Many2one("account.account", string="Expired Points Income")
    membership_promo_account_id = fields.Many2one("account.account", string="Free Points Given")
    membership_journal_id = fields.Many2one("account.journal", string="Membership Journal")
    membership_day_start = fields.Float(
        string="Business Day Starts At", default=6.0,
        help="A guest who arrives at 11 pm and orders again at 1 am is still on the same visit.",
    )

    def _membership_wallet_account(self, wallet):
        self.ensure_one()
        return self[f"membership_{wallet}_account_id"]

    def membership_setup(self):
        """Create whatever is missing. Safe to run again at any time."""
        for company in self:
            company = company.sudo().with_company(company)
            if company.chart_template:
                company._membership_setup_accounting()
                company._membership_setup_payment_methods()
            company._membership_setup_plans()

    def _membership_setup_accounting(self):
        self.ensure_one()
        Account = self.env["account.account"]
        for field, (code, name, account_type) in ACCOUNTS.items():
            if self[field]:
                continue
            # Never touch an existing account: take the next free code.
            while Account.search_count([("code", "=", code), ("company_ids", "in", self.ids)]):
                code = str(int(code) + 10)
            self[field] = Account.create({
                "code": code,
                "name": name,
                "account_type": account_type,
                "company_ids": [Command.link(self.id)],
            })
        if not self.membership_journal_id:
            self.membership_journal_id = self.env["account.journal"].create({
                "name": "Membership",
                "code": self._membership_free_journal_code("PASS"),
                "type": "general",
                "company_id": self.id,
            })

    def _membership_free_journal_code(self, base):
        code, number = base, 1
        while self.env["account.journal"].with_context(active_test=False).search_count(
            [("code", "=", code), ("company_id", "=", self.id)]
        ):
            code, number = f"{base[:4]}{number}", number + 1
        return code

    def _membership_setup_payment_methods(self):
        """One POS payment method per wallet. Closing a session then debits the
        matching points account by itself, through standard POS accounting."""
        self.ensure_one()
        Method = self.env["pos.payment.method"].with_context(active_test=False)
        domain = [("company_id", "=", self.id), ("membership_wallet", "!=", False)]
        journal = Method.search(domain, limit=1).journal_id
        for wallet, name in METHODS:
            if Method.search_count(domain + [("membership_wallet", "=", wallet)]):
                continue
            journal = journal or self.env["account.journal"].create({
                "name": "Membership Points",
                "code": self._membership_free_journal_code("PPTS"),
                "type": "bank",
                "company_id": self.id,
            })
            Method.create({
                "name": name,
                "type": "bank",
                "membership_wallet": wallet,
                "journal_id": journal.id,
                "outstanding_account_id": self._membership_wallet_account(wallet).id,
                "company_id": self.id,
                "sequence": 90,
            })
        # Add them to every POS that is not open right now.
        methods = Method.search(domain)
        for config in self.env["pos.config"].search([("company_id", "=", self.id)]):
            missing = methods - config.payment_method_ids
            if missing and not config.current_session_id:
                config.payment_method_ids = [Command.link(method.id) for method in missing]

    def _membership_setup_plans(self):
        self.ensure_one()
        Plan = self.env["membership.plan"]
        existing = Plan.search([("company_id", "=", self.id)]).mapped("kind")
        if len(existing) == 3:
            return
        Door = self.env["membership.door"]
        doors = Door.search([("company_id", "=", self.id)])
        if not doors:
            doors = Door.create([
                {"name": "Main Entrance", "company_id": self.id, "sequence": 1},
                {"name": "Members Floor", "company_id": self.id, "sequence": 2},
            ])
        main_door = doors[:1]
        values = {
            "black": {
                "name": "Black Card", "sequence": 1, "price": 10000, "points": 15000,
                "visits": 3, "visit_limit": 5000, "carry_points": 5000,
                "description": "15,000 points to enjoy over 3 visits.",
                "door_ids": [Command.set(main_door.ids)],
            },
            "ascend": {
                "name": "Ascend", "sequence": 2,
                "description": "Private floors, member prices and 50,000 points.",
                "door_ids": [Command.set(doors.ids)],
                "term_ids": [
                    Command.create({"years": years, "price": 500000, "points": 50000})
                    for years in (1, 3, 5)
                ],
            },
            "regular": {
                "name": "Regular Wallet", "sequence": 3,
                "description": "1 taka = 1 point. No limits.",
                "door_ids": [Command.set(main_door.ids)],
            },
        }
        Plan.create([
            {**vals, "kind": kind, "company_id": self.id}
            for kind, vals in values.items() if kind not in existing
        ])

    def _membership_post(self, ref, lines, partner=None, date=None):
        """Post one balanced entry in the Membership journal.

        :param lines: list of (account, amount); positive = debit, negative = credit
        """
        self.ensure_one()
        move = self.env["account.move"].sudo().with_company(self).create({
            "move_type": "entry",
            "journal_id": self.membership_journal_id.id,
            "date": date or fields.Date.context_today(self),
            "ref": ref,
            "line_ids": [
                Command.create({
                    "name": ref,
                    "account_id": account.id,
                    "partner_id": partner.id if partner else False,
                    "balance": amount,
                })
                for account, amount in lines if not self.currency_id.is_zero(amount)
            ],
        })
        move.action_post()
        return move
