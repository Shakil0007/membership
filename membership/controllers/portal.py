from odoo import http
from odoo.http import request


class MembershipPortal(http.Controller):

    @http.route("/membership/card/<string:token>", type="http", auth="public", website=False, sitemap=False)
    def membership_card(self, token, **_kwargs):
        """The guest's own page. The link holds a long random token and shows
        the same QR code for ever; the points are read again on every load."""
        member = request.env["membership.member"].sudo().search([("access_token", "=", token)], limit=1)
        if not member or len(token) < 20:
            raise request.not_found()
        response = request.render("membership.card_page", {
            "member": member,
            "black": member._plan("black"),
            "wallets": [
                (member._plan(kind).name, member._plan(kind).description, member._balance(kind))
                for kind in ("black", "ascend", "regular")
                if member._balance(kind) or kind == "regular"
            ],
            "history": member._history(15),
        })
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Robots-Tag"] = "noindex"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @http.route("/my/membership", type="http", auth="user", website=False)
    def my_membership(self, **_kwargs):
        partner = request.env.user.partner_id
        member = request.env["membership.member"].sudo().search([("partner_id", "=", partner.id)], limit=1)
        if not member:
            return request.render("membership.no_card_page")
        return request.redirect(f"/membership/card/{member.access_token}")
