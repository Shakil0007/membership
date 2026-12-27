import { Component, onMounted, proxy, signal, t, useProps } from "@odoo/owl";
import { scanBarcode } from "@web/core/barcode/barcode_dialog";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { ConnectionLostError } from "@web/core/network/rpc";
import { patch } from "@web/core/utils/patch";
import { usePos } from "@point_of_sale/app/hooks/pos_hook";
import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { BarcodeReader } from "@point_of_sale/app/services/barcode_reader_service";
import { PosStore } from "@point_of_sale/app/services/pos_store";
import OrderPaymentValidation from "@point_of_sale/app/utils/order_payment_validation";

const CODE = /^MB[0-9A-Z]{14}$/;
const normalise = (code) => (code || "").replace(/\s+/g, "").toUpperCase();

const points = (value) =>
    value.toLocaleString("en-US", { maximumFractionDigits: 2 });

/** Scan or find a guest, then show what they can use here and now. */
export class MembershipPopup extends Component {
    static template = "membership.MembershipPopup";
    static components = { Dialog };
    props = useProps({ guest: t.object().optional(), close: t.function() });
    input = signal.ref();

    setup() {
        this.pos = usePos();
        this.points = points;
        this.state = proxy({ guest: this.props.guest || null, term: "", rows: null, message: "", busy: false });
        onMounted(() => this.input()?.focus());
    }
    async find() {
        const term = this.state.term.trim();
        if (!term || this.state.busy) {
            return;
        }
        this.state.busy = true;
        this.state.message = "";
        this.state.rows = null;
        try {
            if (CODE.test(normalise(term))) {
                await this.use({ code: normalise(term) });
            } else {
                this.state.rows = (await this.pos.membershipCall("pos_lookup", { term })) || [];
            }
        } finally {
            this.state.busy = false;
            this.state.term = "";
        }
    }
    async use(who) {
        const guest = await this.pos.chooseMembership(who);
        if (guest?.error) {
            this.state.message = guest.error;
        } else if (guest) {
            this.state.guest = guest;
        }
    }
    async camera() {
        this.state.term = (await scanBarcode(this.env)) || "";
        await this.find();
    }
    another() {
        this.state.guest = null;
        this.state.rows = null;
    }
}

patch(BarcodeReader.prototype, {
    async _scan(code) {
        if (this.onMembershipCode && CODE.test(normalise(code))) {
            return this.onMembershipCode(normalise(code));
        }
        return super._scan(...arguments);
    },
});

patch(PosStore.prototype, {
    async setup(env, services) {
        this.membershipGuests = proxy({}); // by partner id
        this.membershipDiscounts = {}; // discount we applied, by order uuid
        if (services.barcode_reader) {
            services.barcode_reader.onMembershipCode = (code) => this.scanMembership(code);
        }
        await super.setup(...arguments);
    },

    get hasMembership() {
        return this.config.payment_method_ids.some((method) => method.membership_wallet);
    },
    getMembershipGuest(order = this.getOrder()) {
        return this.membershipGuests[order?.getPartner()?.id];
    },

    async membershipCall(method, kwargs) {
        try {
            return await this.data.call("membership.member", method, [this.config.id], kwargs);
        } catch (error) {
            if (error instanceof ConnectionLostError) {
                this.dialog.add(AlertDialog, {
                    title: _t("No internet"),
                    body: _t("Membership points need a connection. Take another payment, or try again."),
                });
                return false;
            }
            throw error;
        }
    },

    openMembership() {
        this.dialog.add(MembershipPopup, { guest: this.getMembershipGuest() });
    },
    async scanMembership(code) {
        const guest = await this.chooseMembership({ code });
        if (guest?.error) {
            this.notification.add(guest.error, { type: "danger" });
        } else if (guest) {
            this.dialog.add(MembershipPopup, { guest });
        }
    },
    /** Put the guest on the current order, with their member price. */
    async chooseMembership(who) {
        const guest = await this.membershipCall("pos_lookup", who);
        if (!guest || guest.error) {
            return guest;
        }
        const order = this.getOrder() || this.addNewOrder();
        if (order.finalized) {
            return { error: _t("This order is already paid. Start a new order first.") };
        }
        const current = order.getPartner();
        if (current && current.id !== guest.partner_id && (order.getHasRefundLines() || order.payment_ids.length)) {
            return { error: _t("Remove the payments first, then scan the other guest's card.") };
        }
        let partner = this.models["res.partner"].get(guest.partner_id);
        if (!partner) {
            [partner] = await this.data.searchRead("res.partner", [["id", "=", guest.partner_id]]);
        }
        this.membershipGuests[guest.partner_id] = guest;
        order.setPartner(partner);
        this.applyMembershipDiscount(order);
        return guest;
    },
    applyMembershipDiscount(order) {
        if (!order || order.isRefund || order.finalized) {
            return;
        }
        const before = this.membershipDiscounts[order.uuid] || 0;
        const now = this.getMembershipGuest(order)?.discount || 0;
        for (const line of order.lines) {
            const current = line.discount || 0; // new lines have no value yet
            const ours = before && current === before;
            if (line.qty > 0 && (ours || current < now) && current !== now) {
                line.setDiscount(now);
            }
        }
        this.membershipDiscounts[order.uuid] = now;
    },
    setPartnerToCurrentOrder() {
        super.setPartnerToCurrentOrder(...arguments);
        if (this.hasMembership) {
            this.applyMembershipDiscount(this.getOrder());
        }
    },
    async addLineToOrder(vals, order) {
        const line = await super.addLineToOrder(...arguments);
        if (this.hasMembership && this.getMembershipGuest(order)) {
            this.applyMembershipDiscount(order);
        }
        return line;
    },
    /** Read the guest again when payment starts, so the points are current. */
    async pay() {
        const order = this.getOrder();
        const partner = order?.getPartner();
        if (this.hasMembership && partner && !order.isRefund) {
            try {
                const guest = await this.data.call("membership.member", "pos_lookup", [this.config.id], {
                    partner_id: partner.id,
                });
                if (guest && !guest.error) {
                    this.membershipGuests[partner.id] = guest;
                } else {
                    delete this.membershipGuests[partner.id];
                }
                this.applyMembershipDiscount(order);
            } catch (error) {
                if (!(error instanceof ConnectionLostError)) {
                    throw error;
                }
            }
        }
        return super.pay(...arguments);
    },
    getPaymentMethodFmtAmount(method, order) {
        if (method.membership_wallet && !order.isRefund) {
            const wallet = this.getMembershipGuest(order)?.wallets.find((w) => w.key === method.membership_wallet);
            return wallet?.available ? _t("%s points", points(wallet.available)) : "";
        }
        return super.getPaymentMethodFmtAmount(...arguments);
    },
});

patch(PaymentScreen.prototype, {
    paymentMethodImage(method) {
        if (method.membership_wallet && !method.image) {
            return "/membership/static/description/icon.png";
        }
        return super.paymentMethodImage(...arguments);
    },
    async addNewPaymentLine(method) {
        if (!method.membership_wallet || this.isRefundOrder) {
            return super.addNewPaymentLine(...arguments);
        }
        const guest = this.pos.getMembershipGuest(this.currentOrder);
        if (!guest) {
            this.pos.openMembership();
            return false;
        }
        const wallet = guest.wallets.find((w) => w.key === method.membership_wallet);
        const used = this.paymentLines
            .filter((line) => line.payment_method_id.id === method.id)
            .reduce((sum, line) => sum + line.amount, 0);
        const available = Math.max(0, (wallet?.available || 0) - used);
        if (!available) {
            this.dialog.add(AlertDialog, {
                title: method.name,
                body: used
                    ? _t("All the points the guest can use now are already on this order.")
                    : wallet?.reason || _t("This guest has no points to use here."),
            });
            return false;
        }
        const added = await super.addNewPaymentLine(...arguments);
        const line = this.selectedPaymentLine;
        if (added && line && line.amount > available) {
            line.setAmount(available);
            this.numberBuffer.set(available.toString());
        }
        return added;
    },
});

patch(OrderPaymentValidation.prototype, {
    async askBeforeValidation() {
        const payments = this.order.payment_ids
            .filter((line) => line.payment_method_id.membership_wallet && line.amount > 0)
            .map((line) => ({ wallet: line.payment_method_id.membership_wallet, amount: line.amount }));
        if (payments.length) {
            const partner = this.order.getPartner();
            if (!partner) {
                this.pos.openMembership();
                return false;
            }
            let message;
            try {
                message = await this.pos.data.call("membership.member", "pos_check", [
                    this.pos.config.id,
                    partner.id,
                    payments,
                ]);
            } catch (error) {
                if (!(error instanceof ConnectionLostError)) {
                    throw error;
                }
                message = _t("Membership points need a connection. Remove the points payment, or try again.");
            }
            if (message) {
                this.pos.dialog.add(AlertDialog, { title: _t("Membership"), body: message });
                return false;
            }
        }
        return super.askBeforeValidation(...arguments);
    },
    async afterOrderValidation() {
        delete this.pos.membershipGuests[this.order.getPartner()?.id];
        return super.afterOrderValidation(...arguments);
    },
});
