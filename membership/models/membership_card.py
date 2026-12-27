"""Draws the Membership card as SVG, in credit card proportions (85.6 x 54 mm).

The line pattern is calculated from the guest's QR code, so every card has a
pattern of its own. The same drawing is used on screen, on the guest page and
in the PDF for the card printer.
"""
import hashlib
import math
import random

from markupsafe import Markup, escape
from reportlab.graphics.barcode import qrencoder

from odoo import models

W, H = 856, 540
SANS = "'Helvetica Neue',Helvetica,Arial,'Noto Sans Bengali',sans-serif"

# background from / to, line from / to, text, soft text
STYLES = {
    "black": ("#1B1A1E", "#060607", "#F3D28A", "#8A6428", "#F7EBD0", "#B79E6C"),
    "ascend": ("#0E4A45", "#04211F", "#E9F7D8", "#4FA08C", "#F2FBF0", "#9CCBBB"),
    "regular": ("#3A2A5C", "#170F2B", "#FFC1A1", "#8A5A9E", "#FFF1E8", "#C6A9C9"),
}


def _mix(start, end, ratio):
    pairs = [(int(start[i:i + 2], 16), int(end[i:i + 2], 16)) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(a + (b - a) * ratio):02X}" for a, b in pairs)


def _path(points):
    return "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in points)


def _rosette(rnd):
    """Black Card: an engraved rosette running off the right edge."""
    cx, cy = 640, 270
    petals, inner = rnd.choice([5, 7, 8, 9, 11, 13]), rnd.choice([3, 4, 5, 6])
    phase, depth = rnd.uniform(0, math.tau), rnd.uniform(0.10, 0.2)
    paths = []
    for ring in range(26):
        radius, twist = 26 + ring * 14.5, ring * rnd.uniform(0.02, 0.05)
        points = []
        for step in range(181):
            angle = math.tau * step / 180
            wave = depth * math.cos(petals * angle + phase + twist * 4)
            wave += depth * 0.45 * math.sin(inner * petals * angle / 2 * 2 - phase + twist)
            r = radius * (1 + wave)
            points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
        paths.append(_path(points))
    return paths


def _ascent(rnd):
    """Ascend: ridgelines that climb towards the top right corner."""
    peaks = [(rnd.uniform(0.1, 0.95), rnd.uniform(40, 120), rnd.uniform(0.05, 0.13)) for _ in range(6)]
    peaks.append((rnd.uniform(0.70, 0.84), 190, 0.10))
    paths = []
    for line in range(34):
        level = 610 - line * 14
        fade = max(0.0, 1 - line / 36)
        points = []
        for step in range(108):
            x = step / 107
            y = level - 210 * x * x
            y -= fade * sum(h * math.exp(-(((x - p) / w) ** 2)) for p, h, w in peaks)
            y += 3 * math.sin(x * 40 + line)
            points.append((x * W, y))
        paths.append(_path(points))
    return paths


def _tide(rnd):
    """Regular Wallet: two crossing tides."""
    paths = []
    f1, f2 = rnd.uniform(1.2, 2.2), rnd.uniform(2.4, 3.8)
    p1, p2 = rnd.uniform(0, math.tau), rnd.uniform(0, math.tau)
    for line in range(40):
        t = line / 39
        points = []
        for step in range(96):
            x = step / 95
            swell = 90 * math.sin(math.tau * f1 * x + p1 + t * 1.6)
            swell += 46 * math.sin(math.tau * f2 * x + p2 - t * 2.4)
            points.append((x * W, 60 + t * 440 + swell * (0.25 + 0.75 * x)))
        paths.append(_path(points))
    return paths


PATTERNS = {"black": _rosette, "ascend": _ascent, "regular": _tide}


def _qr_path(text, x, y, size):
    """The QR code as one vector path, sharp at any print size."""
    qr = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    qr.addData(text)
    qr.make()
    count = qr.getModuleCount()
    cell = size / count
    return "".join(
        f"M{x + col * cell:.2f} {y + row * cell:.2f}h{cell + .15:.2f}v{cell + .15:.2f}h-{cell + .15:.2f}z"
        for row in range(count) for col in range(count) if qr.isDark(row, col)
    )


class MembershipMemberCard(models.Model):
    _name = "membership.member"
    _description = "Membership Guest"

    def _card_frame(self, side, content, lines_opacity):
        level = self.level or "regular"
        bg1, bg2, line1, line2, _text, _soft = STYLES[level]
        seed = int(hashlib.sha256((self.code or "new").encode()).hexdigest()[:12], 16)
        if side.endswith("p"):
            # The PDF engine cannot draw gradients: use plain colours, square corners
            # for the card printer, and shade the lines one by one.
            paths = PATTERNS[level](random.Random(seed))
            ground = self._card_ground()
            lines = "".join(
                f'<path d="{d}" stroke="{_mix(ground, _mix(line2, line1, i / len(paths)), lines_opacity)}"/>'
                for i, d in enumerate(paths)
            )
            return Markup(
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 4 {W} {H - 8}" width="100%" style="display:block;overflow:hidden">'
                f'<rect width="{W}" height="{H}" fill="{ground}"/><g fill="none" stroke-width="1.25">{lines}</g>'
            ) + content + Markup("</svg>")
        uid = f"pp{self.id or 0}{side}"
        lines = "".join(f'<path d="{d}"/>' for d in PATTERNS[level](random.Random(seed)))
        return Markup(
            f'<svg xmlns="http://www.w3.org/2000/svg" class="o_membership_svg" viewBox="0 0 {W} {H}" width="100%" role="img">'
            f'<defs><linearGradient id="{uid}b" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{bg1}"/><stop offset="1" stop-color="{bg2}"/></linearGradient>'
            f'<linearGradient id="{uid}l" gradientUnits="userSpaceOnUse" x1="180" y1="540" x2="856" y2="0">'
            f'<stop offset="0" stop-color="{line2}"/><stop offset="1" stop-color="{line1}"/></linearGradient>'
            f'<clipPath id="{uid}c"><rect width="{W}" height="{H}" rx="32"/></clipPath></defs>'
            f'<g clip-path="url(#{uid}c)"><rect width="{W}" height="{H}" fill="url(#{uid}b)"/>'
            f'<g fill="none" stroke="url(#{uid}l)" stroke-width="1.25" opacity="{lines_opacity}">{lines}</g>'
        ) + content + Markup("</g></svg>")

    def _card_ground(self):
        """Plain background colour of the printed card."""
        return _mix(*STYLES[self.level or "regular"][:2], 0.6)

    def _text(self, x, y, size, value, color, weight=400, spacing=0, anchor="start"):
        return Markup(
            f'<text x="{x}" y="{y}" font-family="{SANS}" font-size="{size}" font-weight="{weight}" '
            f'letter-spacing="{spacing}" fill="{color}" text-anchor="{anchor}">'
        ) + escape(value or "") + Markup("</text>")

    def _card_svg(self, side="front", live=True):
        """:param live: show the current points (screen), or leave them out (print)"""
        self.ensure_one()
        level = self.level or "regular"
        _bg1, bg2, line1, _line2, text, soft = STYLES[level]
        name = (self.partner_id.name or "").strip()
        name_size = 40 if len(name) <= 22 else max(20, int(40 * 22 / len(name)))
        company = (self.company_id.name or "").upper()
        if side == "front":
            title = {"black": "BLACK", "ascend": "ASCEND", "regular": "MEMBER"}[level]
            until = self.active_membership_id.end_date
            foot = self.env._("Valid until %s", until.strftime("%m/%y")) if until else ""
            content = (
                self._text(56, 88, 24, company[:28], soft, 500, 4)
                + self._text(52, 292, 92 if len(title) < 7 else 76, title, line1, 300, 14)
                + self._text(56, 446, name_size, name, text, 500, 1)
                + self._text(56, 490, 26, self.code_short, soft, 400, 4)
                + self._text(800, 490, 24, foot, text, 400, 1, "end")
            )
            return self._card_frame("f" + ("l" if live else "p"), content, 0.85)

        qr = _qr_path(self.code or "-", 84, 126, 288)
        content = (
            Markup('<rect x="56" y="98" width="344" height="344" rx="26" fill="#FFFFFF"/>')
            + Markup(f'<path d="{qr}" fill="{bg2}"/>')
            + self._text(446, 150, 24, self.level_name.upper(), line1, 600, 3)
            + self._text(446, 200, min(name_size, 34), name, text, 500, 0.5)
        )
        if live:
            content += (
                self._text(446, 318, 66, f"{self.total_points:,.0f}", text, 300, 0)
                + self._text(446, 356, 25, self.env._("points available"), soft, 400, 1)
            )
        else:
            content += (
                self._text(446, 314, 25, self.env._("Show this code at the entrance"), text, 400, 0)
                + self._text(446, 348, 25, self.env._("and when you pay."), text, 400, 0)
            )
        content += self._text(446, 438, 26, self.code_short, soft, 400, 5)
        return self._card_frame("b" + ("l" if live else "p"), content, 0.22)
