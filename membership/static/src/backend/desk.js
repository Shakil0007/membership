import { Component, onWillStart, proxy, signal, markup, usePlugin, useProps } from "@odoo/owl";
import { BarcodePlugin } from "@barcodes/barcode_plugin";
import { scanBarcode } from "@web/core/barcode/barcode_dialog";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const MODEL = "membership.member";

export class MembershipDesk extends Component {
    static template = "membership.Desk";
    props = useProps(standardActionServiceProps);
    searchRef = signal.ref();

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.barcode = usePlugin(BarcodePlugin);
        useBus(this.barcode.bus, "barcode_scanned", (ev) => this.find(ev.detail.barcode));
        this.state = proxy({
            info: null, // journals, prices, recent guests
            term: "",
            rows: null, // search results
            guest: null,
            form: null, // "new", "black", "regular" or "ascend"
            busy: false,
            values: {},
        });
        this.quickAmounts = [1000, 5000, 10000, 50000];
        onWillStart(async () => {
            this.state.info = await this.orm.call(MODEL, "desk_init", []);
            const memberId = this.props.action.params?.member_id;
            if (memberId) {
                await this.open(memberId);
            }
        });
    }

    number(value) {
        return Math.round(value).toLocaleString("en-US");
    }
    money(value) {
        return `${this.state.info.currency} ${this.number(value)}`;
    }
    svg(value) {
        // Drawn by our own server code; guest names are escaped there.
        return markup(value);
    }

    // ------------------------------------------------------------- find guest
    async find(term) {
        this.state.term = term;
        if (!term.trim()) {
            this.state.rows = null;
            return;
        }
        const result = await this.orm.call(MODEL, "desk_search", [term]);
        if (this.state.term !== term) {
            return; // a newer search is running
        }
        if (result.member_id) {
            this.state.term = "";
            this.state.rows = null;
            return this.open(result.member_id);
        }
        this.state.rows = result.rows;
    }
    async scan() {
        const code = await scanBarcode(this.env);
        if (code) {
            await this.find(code);
        }
    }
    async open(id) {
        this.state.guest = await this.orm.call(MODEL, "desk_read", [[id]]);
        this.state.form = null;
    }
    get rows() {
        return this.state.rows || this.state.info.recent;
    }

    // ------------------------------------------------------------------ forms
    show(form) {
        this.state.form = form;
        const journal = this.state.info.journals[0];
        this.state.values = {
            name: "",
            phone: /^[+\d][\d\s-]{5,}$/.test(this.state.term) ? this.state.term : "",
            email: "",
            amount: "",
            reference: "",
            journal: journal?.id,
            term: this.state.info.terms[0]?.id,
        };
    }
    newGuest() {
        this.state.guest = null;
        this.show("new");
    }
    setAmount(amount) {
        this.state.values.amount = String(amount);
    }
    get term() {
        return this.state.info.terms.find((term) => term.id === this.state.values.term);
    }
    /** What the guest pays and gets, in one place for the button and summary. */
    get summary() {
        const { form, values, info, guest } = this.state;
        if (form === "black") {
            return { pay: info.black.price, points: info.black.points };
        }
        if (form === "ascend" && this.term) {
            return { pay: this.term.price, points: this.term.points + guest.carry };
        }
        const amount = Number(String(values.amount).replace(/,/g, "")) || 0;
        return { pay: amount, points: amount };
    }
    get canReceive() {
        return !this.state.busy && this.state.values.journal && this.summary.pay > 0;
    }

    async run(work) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            return await work();
        } finally {
            this.state.busy = false;
        }
    }
    createGuest() {
        const { name, phone, email } = this.state.values;
        return this.run(async () => {
            const id = await this.orm.call(MODEL, "desk_create_guest", [name, phone, email]);
            this.state.term = "";
            this.state.rows = null;
            await this.open(id);
            await this.refresh();
        });
    }
    receive() {
        const { form, values, guest } = this.state;
        return this.run(async () => {
            const result = await this.orm.call(MODEL, "desk_receive", [[guest.id], form, values.journal], {
                amount: this.summary.pay,
                term_id: form === "ascend" ? values.term : null,
                reference: values.reference || null,
            });
            this.notification.add(
                _t("%(points)s points added. Receipt %(name)s.", {
                    points: this.number(result.points),
                    name: result.name,
                }),
                { type: "success" }
            );
            await this.open(guest.id);
            await this.refresh();
        });
    }
    async refresh() {
        this.state.info = await this.orm.call(MODEL, "desk_init", []);
    }

    // ------------------------------------------------------------------- card
    async copyLink() {
        await browser.navigator.clipboard.writeText(this.state.guest.url);
        this.notification.add(_t("Card link copied. Send it to the guest on WhatsApp or SMS."), { type: "success" });
    }
    openCard() {
        browser.open(this.state.guest.url, "_blank");
    }
    async printCard() {
        this.action.doAction(await this.orm.call(MODEL, "action_print_card", [[this.state.guest.id]]));
    }
    openGuest() {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: MODEL,
            res_id: this.state.guest.id,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("membership.desk", MembershipDesk);
