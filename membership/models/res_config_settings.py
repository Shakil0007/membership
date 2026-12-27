from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    membership_day_start = fields.Float(related="company_id.membership_day_start", readonly=False)
    membership_black_account_id = fields.Many2one(related="company_id.membership_black_account_id", readonly=False)
    membership_ascend_account_id = fields.Many2one(related="company_id.membership_ascend_account_id", readonly=False)
    membership_regular_account_id = fields.Many2one(related="company_id.membership_regular_account_id", readonly=False)
    membership_deferred_account_id = fields.Many2one(related="company_id.membership_deferred_account_id", readonly=False)
    membership_income_account_id = fields.Many2one(related="company_id.membership_income_account_id", readonly=False)
    membership_breakage_account_id = fields.Many2one(related="company_id.membership_breakage_account_id", readonly=False)
    membership_promo_account_id = fields.Many2one(related="company_id.membership_promo_account_id", readonly=False)
    membership_journal_id = fields.Many2one(related="company_id.membership_journal_id", readonly=False)

    def action_membership_setup(self):
        self.env.company.membership_setup()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._("Membership is ready. Accounts, plans and POS payment methods are in place."),
            },
        }
