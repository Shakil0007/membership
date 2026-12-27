import secrets
from datetime import timedelta
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .membership_plan import WALLETS

# No 0/O or 1/I: staff sometimes have to type the code by hand.
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
CODE_PREFIX = "MB"


class MembershipMember(models.Model):
    _name = "membership.member"
    _inherit = ["membership.member", "mail.thread"]
    _rec_name = "partner_id"
    _order = "id desc"

    partner_id = fields.Many2one("res.partner", string="Guest", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    phone = fields.Char(related="partner_id.phone", readonly=False)
    email = fields.Char(related="partner_id.email", readonly=False)
    photo = fields.Image(related="partner_id.avatar_512", string="Photo")

    code = fields.Char(
        string="QR Code", readonly=True, copy=False, index=True, groups="membership.group_reception",
        default=lambda self: self._new_code(),
    )
    code_short = fields.Char(string="Card No.", compute="_compute_code_short", store=True, compute_sudo=True)
    access_token = fields.Char(
        readonly=True, copy=False, index=True, groups="membership.group_reception",
        default=lambda self: secrets.token_urlsafe(24),
    )
    blocked = fields.Boolean(tracking=True, help="A blocked card opens no door and pays for nothing.")

    black_state = fields.Selection(
        [("none", "No Card"), ("active", "In Use"), ("finished", "Finished")],
        string="Black Card", default="none", readonly=True, tracking=True, copy=False,
    )
    visits_used = fields.Integer(string="Visits Used", compute="_compute_balances", store=True)
    membership_ids = fields.One2many("membership.subscription", "member_id")
    active_membership_id = fields.Many2one("membership.subscription", compute="_compute_level", store=True, string="Ascend")
    ready_for_ascend = fields.Boolean(compute="_compute_level", store=True)
    level = fields.Selection(
        [("regular", "Guest"), ("black", "Black Card"), ("ascend", "Ascend")],
        compute="_compute_level", store=True, index=True,
    )
    level_name = fields.Char(compute="_compute_level_name")

    move_ids = fields.One2many("membership.move", "member_id")
    deposit_ids = fields.One2many("membership.deposit", "member_id")
    entry_ids = fields.One2many("membership.entry", "member_id")
    black_points = fields.Float(compute="_compute_balances", store=True, digits=(16, 2))
    ascend_points = fields.Float(compute="_compute_balances", store=True, digits=(16, 2))
    regular_points = fields.Float(string="Regular Wallet", compute="_compute_balances", store=True, digits=(16, 2))
    total_points = fields.Float(string="Points Left", compute="_compute_balances", store=True, digits=(16, 2))
    used_points = fields.Float(string="Points Used", compute="_compute_balances", store=True, digits=(16, 2))
    deposited = fields.Monetary(string="Taka Deposited", compute="_compute_deposited", store=True)

    card_front = fields.Html(compute="_compute_card", sanitize=False)
    card_back = fields.Html(compute="_compute_card", sanitize=False)

    _partner_unique = models.Constraint(
        "UNIQUE(partner_id, company_id)", "This guest already has a Membership card."
    )
    _code_unique = models.Constraint("UNIQUE(code)", "This QR code is already in use.")
    _token_unique = models.Constraint("UNIQUE(access_token)", "This link is already in use.")

    # ------------------------------------------------------------------ fields
    @api.model
    def _new_code(self):
        return CODE_PREFIX + "".join(secrets.choice(ALPHABET) for _i in range(14))

    @api.depends("code")
    def _compute_code_short(self):
        for member in self:
            member.code_short = f"MB {member.code[2:6]} {member.code[6:10]}" if member.code else ""

    @api.depends("move_ids.points", "move_ids.used", "move_ids.visit_date")
    def _compute_balances(self):
        for member in self:
            moves = member.move_ids
            for wallet, _name in WALLETS:
                member[f"{wallet}_points"] = sum(moves.filtered(lambda m: m.wallet == wallet).mapped("points"))
            member.total_points = member.black_points + member.ascend_points + member.regular_points
            member.used_points = sum(moves.mapped("used"))
            member.visits_used = len(member._black_visits())

    @api.depends("deposit_ids.amount", "deposit_ids.state")
    def _compute_deposited(self):
        for member in self:
            member.deposited = sum(member.deposit_ids.filtered(lambda d: d.state == "done").mapped("amount"))

    @api.depends("membership_ids.state", "black_state")
    def _compute_level(self):
        for member in self:
            member.active_membership_id = member.membership_ids.filtered(lambda m: m.state == "active")[:1]
            member.ready_for_ascend = bool(member.membership_ids.filtered(lambda m: m.state == "ready"))
            if member.active_membership_id:
                member.level = "ascend"
            elif member.black_state == "active" or member.ready_for_ascend:
                member.level = "black"
            else:
                member.level = "regular"

    def _compute_level_name(self):
        for member in self:
            name = member._plan(member.level).name
            member.level_name = name or dict(WALLETS)[member.level]

    @api.depends("partner_id.name", "code", "level", "total_points")
    def _compute_card(self):
        for member in self:
            member.card_front = member.sudo()._card_svg("front")
            member.card_back = member.sudo()._card_svg("back")

    # Points, cards and links only change through deposits, payments and buttons.
    _PROTECTED = {
        "code", "access_token", "black_state", "level", "ready_for_ascend", "active_membership_id", "visits_used",
        "black_points", "ascend_points", "regular_points", "total_points", "used_points", "deposited", "code_short",
        "company_id", "partner_id",
    }

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            allowed = {"partner_id", "company_id"}
            vals_list = [
                {key: value for key, value in vals.items() if key not in self._PROTECTED - allowed} for vals in vals_list
            ]
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if self._PROTECTED & set(vals):
                raise AccessError(_("This can only be changed through a deposit, a payment or the card buttons."))
            if "blocked" in vals and not self.env.user.has_group("membership.group_manager"):
                raise AccessError(_("Only a Membership Manager can block a card."))
        return super().write(vals)

    # ------------------------------------------------------------------- rules
    def _plan(self, kind):
        self.ensure_one()
        return self.env["membership.plan"]._get(kind, self.company_id)

    def _balance(self, wallet):
        self.ensure_one()
        return self[f"{wallet}_points"]

    def _lock(self):
        """Two tills can never spend the same points: the second one waits here."""
        self.ensure_one()
        self.env.flush_all()
        self.env.cr.execute("SELECT id FROM membership_member WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset()

    def _business_date(self, when=None):
        """The visit's day. Before the start hour it still counts as yesterday."""
        company = self.company_id
        tz = ZoneInfo(company.partner_id.tz or self.env.user.tz or "UTC")
        local = (when or fields.Datetime.now()).replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
        return (local - timedelta(hours=company.membership_day_start)).date()

    def _black_visits(self):
        """{visit day: points used on it} for the Black Card."""
        self.ensure_one()
        days = {}
        for move in self.move_ids:
            if move.wallet == "black" and move.kind in ("spend", "refund"):
                days[move.visit_date] = days.get(move.visit_date, 0) + move.used
        return {day: used for day, used in days.items() if used > 0.005}

    def _last_black_visit(self):
        return max(self._black_visits(), default=None)

    def _available(self, wallet, config):
        """How many points can be used right now, and why not more."""
        self.ensure_one()
        plan, balance = self._plan(wallet), self._balance(wallet)
        if not plan._accepts(config):
            return 0, _("Not accepted in %s", config.name)
        if balance <= 0:
            return 0, _("No points left")
        if wallet == "black":
            visits, today = self._black_visits(), self._business_date()
            if today not in visits and len(visits) >= plan.visits:
                return 0, _("All %s visits are used", plan.visits)
            left_today = max(0, plan.visit_limit - visits.get(today, 0))
            if not left_today:
                return 0, _("Today's %s points are used", f"{plan.visit_limit:,.0f}")
            return min(balance, left_today), ""
        if wallet == "ascend" and not self.active_membership_id:
            return 0, _("Ascend is not active")
        return balance, ""

    def _check_can_use(self, wallet, amount, config):
        self.ensure_one()
        if self.blocked:
            raise UserError(_("This card is blocked. Please call a manager."))
        available, reason = self._available(wallet, config)
        if self.currency_id.compare_amounts(amount, available) > 0:
            name = self._plan(wallet).name
            message = _("%(name)s: %(available)s points can be used now.", name=name, available=f"{available:,.2f}")
            raise UserError(f"{message} {reason}".strip())

    def _discount(self, config):
        """Best discount among the plans the guest really holds."""
        self.ensure_one()
        kinds = {self.level, "regular"} if self.level != "black" or self.black_state == "active" else {"regular"}
        return max((self._plan(kind)._discount(config) for kind in kinds), default=0)

    def _may_enter(self, door):
        self.ensure_one()
        if self.blocked:
            return False, _("This card is blocked. Please call a manager.")
        plans = door.plan_ids
        if self.level == "ascend" and self._plan("ascend") in plans:
            return True, _("Ascend member until %s", self.active_membership_id.end_date.strftime("%d %b %Y"))
        if self._plan("black") in plans:
            if self.black_state == "active":
                return True, self._visit_text()
            if self.black_state == "finished" and self._last_black_visit() == self._business_date():
                return True, _("Last Black Card visit is still running")
        if self._plan("regular") in plans and self.regular_points > 0:
            return True, _("Regular Wallet: %s points", f"{self.regular_points:,.0f}")
        if self.ready_for_ascend:
            return False, _("The Black Card is finished. Ask reception to activate Ascend.")
        return False, _("This card does not open %s. Please ask reception.", door.name)

    def _visit_text(self):
        self.ensure_one()
        if self.black_state == "none":
            return ""
        return _(
            "Black Card: %(used)s of %(total)s visits used",
            used=len(self._black_visits()), total=self._plan("black").visits,
        )

    def _open_membership(self):
        return self.membership_ids.filtered(lambda m: m.state in ("ready", "active"))[:1]

    def _carry_points(self):
        """Black Card points that move into the guest's first Ascend membership."""
        self.ensure_one()
        had_ascend = self.membership_ids.filtered(lambda m: m.state in ("active", "expired") and m.start_date)
        if self.black_state != "finished" or had_ascend:
            return 0
        return self._plan("black").carry_points

    def _add_points(self, wallet, kind, points, **values):
        self.ensure_one()
        return self.env["membership.move"].sudo().create({
            "member_id": self.id, "wallet": wallet, "kind": kind, "points": points, **values,
        })

    def _after_consumption(self):
        """After the last Black Card visit the guest moves on to Ascend."""
        self.ensure_one()
        plan = self._plan("black")
        if self.black_state != "active" or len(self._black_visits()) < plan.visits:
            return
        self.black_state = "finished"
        if self._open_membership():
            return
        membership = self.env["membership.subscription"].sudo().create({"member_id": self.id, "from_black": True})
        if self._plan("ascend").auto_activate:
            membership._activate_free()
        self.message_post(body=_("Black Card finished. The guest can now become an Ascend member."))

    def _expire_wallet(self, wallet, note):
        self.ensure_one()
        self._lock()
        points = self._balance(wallet)
        if points <= 0:
            return
        self._add_points(wallet, "expire", -points, note=note)
        company = self.company_id
        company._membership_post(
            f"{note} - {self.display_name}",
            [(company._membership_wallet_account(wallet), points), (company.membership_breakage_account_id, -points)],
            self.partner_id,
        )

    # ------------------------------------------------------------------ lookup
    @api.model
    def _find_by_code(self, code):
        code = "".join((code or "").split()).upper()
        if len(code) != 16 or not code.startswith(CODE_PREFIX):
            return self.browse()
        return self.sudo().search([("code", "=", code)], limit=1)

    @api.model
    def _find_by_partner(self, partner, company):
        if not partner:
            return self.browse()
        return self.sudo().search(
            [("partner_id", "in", (partner | partner.commercial_partner_id).ids), ("company_id", "=", company.id)], limit=1
        )

    # ----------------------------------------------------------------- buttons
    def _card_url(self):
        self.ensure_one()
        return f"{self.get_base_url()}/membership/card/{self.sudo().access_token}"

    def action_open_card(self):
        return {"type": "ir.actions.act_url", "url": self._card_url(), "target": "new"}

    def action_print_card(self):
        return self.env.ref("membership.action_report_membership_card").report_action(self)

    def action_replace_card(self):
        """Lost card: a new QR code and link, the old ones stop working at once."""
        if not self.env.user.has_group("membership.group_manager"):
            raise AccessError(_("Only a Membership Manager can replace a card."))
        for member in self:
            member.sudo().write({"code": self._new_code(), "access_token": secrets.token_urlsafe(24)})
            member.message_post(body=_("Card replaced. The old QR code no longer works."))

    def action_view_moves(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("membership.action_move")
        return {**action, "domain": [("member_id", "=", self.id)], "context": {}}

    def action_open_desk(self):
        self.ensure_one()
        return {
            "type": "ir.actions.client", "tag": "membership.desk", "name": _("Reception"),
            "params": {"member_id": self.id},
        }

    # ------------------------------------------------------------ reception desk
    @api.model
    def _check_desk(self):
        if not self.env.user.has_group("membership.group_reception"):
            raise AccessError(_("You do not have access to the Membership reception desk."))

    @api.model
    def desk_init(self):
        self._check_desk()
        company = self.env.company
        black, ascend = (self.env["membership.plan"]._get(kind, company) for kind in ("black", "ascend"))
        journals = self.env["account.journal"].sudo().search([
            ("company_id", "=", company.id), ("type", "in", ("cash", "bank")),
            ("id", "not in", self.env["pos.payment.method"].sudo().search([
                ("company_id", "=", company.id), ("membership_wallet", "!=", False),
            ]).journal_id.ids),
        ])
        # A POS cash drawer has its own cash count: keep reception money apart.
        drawers = self.env["pos.payment.method"].sudo().search([("type", "=", "cash")]).journal_id
        journals = (journals - drawers) or journals
        return {
            "ready": bool(company.membership_journal_id and black and ascend and journals),
            "currency": company.currency_id.symbol,
            "journals": [{"id": j.id, "name": j.name} for j in journals],
            "black": {
                "price": black.price, "points": black.points, "visits": black.visits, "limit": black.visit_limit,
            },
            "terms": [
                {"id": t.id, "name": t.display_name, "price": t.price, "points": t.points} for t in ascend.term_ids
            ],
            "recent": self._desk_rows(self.search([("company_id", "=", company.id)], order="write_date desc", limit=8)),
        }

    def _desk_rows(self, members):
        return [
            {
                "id": m.id, "name": m.partner_id.name, "phone": m.partner_id.phone or "", "level": m.level,
                "level_name": m.level_name, "points": m.total_points, "ready": m.ready_for_ascend,
            }
            for m in members
        ]

    @api.model
    def desk_search(self, term):
        self._check_desk()
        term = (term or "").strip()
        member = self._find_by_code(term)
        if member and member.company_id == self.env.company:
            return {"member_id": member.id}
        rows = self.search([
            ("company_id", "=", self.env.company.id),
            "|", "|", ("partner_id.name", "ilike", term), ("partner_id.phone", "ilike", term), ("code_short", "ilike", term),
        ], limit=20)
        return {"rows": self._desk_rows(rows)}

    @api.model
    def desk_create_guest(self, name, phone, email=None):
        self._check_desk()
        name, phone, email = ((value or "").strip() for value in (name, phone, email))
        if not name or not phone:
            raise UserError(_("Please enter the guest's name and phone number."))
        Partner = self.env["res.partner"].sudo()
        partner = Partner.search([("phone", "=", phone), ("company_id", "in", (False, self.env.company.id))], limit=1)
        member = self._find_by_partner(partner, self.env.company)
        if member:
            raise UserError(_("This phone number already belongs to %s.", member.partner_id.name))
        if not partner or partner.name.lower() != name.lower():
            partner = Partner.create({"name": name, "phone": phone, "email": email or False})
        return self.create({"partner_id": partner.id}).id

    def desk_read(self):
        self._check_desk()
        self.ensure_one()
        self.check_access("read")
        member = self.sudo()
        membership = member.active_membership_id
        black = member._plan("black")
        return {
            "id": member.id,
            "name": member.partner_id.name,
            "phone": member.partner_id.phone or "",
            "level": member.level,
            "level_name": member.level_name,
            "blocked": member.blocked,
            "front": str(member._card_svg("front")),
            "back": str(member._card_svg("back")),
            "url": member._card_url(),
            "black_state": member.black_state,
            "visits_used": member.visits_used,
            "visits": black.visits,
            "visit_text": member._visit_text(),
            "ready": member.ready_for_ascend,
            "carry": member._carry_points(),
            "until": membership.end_date.strftime("%d %b %Y") if membership else "",
            "wallets": [
                {"key": wallet, "name": member._plan(wallet).name or name, "points": member._balance(wallet)}
                for wallet, name in WALLETS
            ],
            "used": member.used_points,
            "deposited": member.deposited,
            "history": member._history(12),
        }

    def desk_receive(self, kind, journal_id, amount=0, term_id=None, reference=None):
        self._check_desk()
        self.ensure_one()
        self.check_access("write")
        deposit = self.env["membership.deposit"]._receive(
            self, kind, self.env["account.journal"].sudo().browse(journal_id).exists(), amount=amount,
            term=self.env["membership.plan.term"].sudo().browse(term_id or []), reference=reference,
        )
        return {"name": deposit.name, "points": deposit.points}

    def _history(self, limit):
        self.ensure_one()
        kinds = dict(self.env["membership.move"]._fields["kind"]._description_selection(self.env))
        moves = self.env["membership.move"].sudo().search([("member_id", "=", self.id)], limit=limit)
        return [
            {
                "id": move.id,
                "date": fields.Datetime.context_timestamp(self, move.date).strftime("%d %b, %H:%M"),
                "kind": kinds[move.kind],
                "wallet": dict(WALLETS)[move.wallet],
                "where": move.pos_config_id.name or move.note or "",
                "points": move.points,
            }
            for move in moves
        ]
