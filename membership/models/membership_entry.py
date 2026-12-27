from odoo import _, api, fields, models
from odoo.exceptions import AccessError


class MembershipEntry(models.Model):
    _name = "membership.entry"
    _description = "Membership Entry Log"
    _order = "id desc"
    _rec_name = "member_id"

    date = fields.Datetime(default=fields.Datetime.now, readonly=True, index=True)
    member_id = fields.Many2one("membership.member", string="Guest", readonly=True, index=True, ondelete="cascade")
    door_id = fields.Many2one("membership.door", string="Entrance", required=True, readonly=True)
    company_id = fields.Many2one(related="door_id.company_id", store=True)
    allowed = fields.Boolean(readonly=True)
    reason = fields.Char(readonly=True)
    user_id = fields.Many2one("res.users", string="Scanned By", default=lambda self: self.env.user, readonly=True)

    @api.model
    def gate_doors(self):
        self._check_gate()
        doors = self.env["membership.door"].sudo().search([("company_id", "=", self.env.company.id)])
        return [{"id": door.id, "name": door.name, "floor": door.floor or ""} for door in doors]

    @api.model
    def gate_scan(self, code, door_id):
        """Called by the entry screen: may this guest walk in?"""
        self._check_gate()
        door = self.env["membership.door"].sudo().browse(door_id).exists()
        if not door or door.company_id != self.env.company:
            return {"allowed": False, "title": _("Choose an entrance first"), "reason": ""}
        member = self.env["membership.member"].sudo()._find_by_code(code)
        if not member:
            return {
                "allowed": False,
                "title": _("Card not found"),
                "reason": _("This QR code is not a Membership card."),
            }
        allowed, reason = member._may_enter(door)
        self.sudo().create({
            "member_id": member.id, "door_id": door.id, "allowed": allowed,
            "reason": reason, "user_id": self.env.uid,
        })
        return {
            "allowed": allowed,
            "title": _("Welcome, %s", member.partner_id.name) if allowed else _("Entry not allowed"),
            "reason": reason,
            "name": member.partner_id.name,
            "photo": f"/web/image/membership.member/{member.id}/photo",
            "plan": member.level_name,
            "level": member.level,
            "points": member.total_points,
        }

    def _check_gate(self):
        if not self.env.user.has_group("membership.group_gate"):
            raise AccessError(_("You do not have access to the Membership entry screen."))
