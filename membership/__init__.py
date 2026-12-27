from . import controllers, models


def post_init_hook(env):
    """Prepare plans, accounts and POS payment methods for each company that
    already has a chart of accounts."""
    for company in env["res.company"].search([("chart_template", "!=", False)]):
        company.membership_setup()
