import { Component, onWillStart, onWillUnmount, proxy, usePlugin, useProps } from "@odoo/owl";
import { BarcodePlugin } from "@barcodes/barcode_plugin";
import { scanBarcode } from "@web/core/barcode/barcode_dialog";
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const DOOR_KEY = "membership.door";
const VOICE_KEY = "membership.voice";
const SHOW_RESULT_MS = 7000;

/** Full screen entry check. One scan, one big answer. */
export class MembershipGate extends Component {
    static template = "membership.Gate";
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.barcode = usePlugin(BarcodePlugin);
        useBus(this.barcode.bus, "barcode_scanned", (ev) => this.check(ev.detail.barcode));
        this.state = proxy({
            doors: [],
            door: null,
            result: null,
            busy: false,
            typed: "",
            voice: browser.localStorage.getItem(VOICE_KEY) !== "off",
        });
        onWillStart(async () => {
            this.state.doors = await this.orm.call("membership.entry", "gate_doors", []);
            const saved = Number(browser.localStorage.getItem(DOOR_KEY));
            this.state.door = this.state.doors.find((door) => door.id === saved)?.id || this.state.doors[0]?.id;
        });
        onWillUnmount(() => browser.clearTimeout(this.timer));
    }

    chooseDoor(id) {
        this.state.door = Number(id);
        browser.localStorage.setItem(DOOR_KEY, id);
    }
    toggleVoice() {
        this.state.voice = !this.state.voice;
        browser.localStorage.setItem(VOICE_KEY, this.state.voice ? "on" : "off");
    }
    number(value) {
        return Math.round(value).toLocaleString("en-US");
    }

    async scan() {
        const code = await scanBarcode(this.env);
        if (code) {
            await this.check(code);
        }
    }
    async submitTyped() {
        const code = this.state.typed;
        this.state.typed = "";
        await this.check(code);
    }
    async check(code) {
        if (this.state.busy || !code) {
            return;
        }
        this.state.busy = true;
        browser.clearTimeout(this.timer);
        try {
            this.state.result = await this.orm.call("membership.entry", "gate_scan", [code, this.state.door]);
        } finally {
            this.state.busy = false;
        }
        this.say(this.state.result.title);
        this.timer = browser.setTimeout(() => (this.state.result = null), SHOW_RESULT_MS);
    }
    say(text) {
        const speech = browser.speechSynthesis;
        if (!this.state.voice || !speech) {
            return;
        }
        speech.cancel();
        const words = new SpeechSynthesisUtterance(text);
        words.lang = "en-GB";
        words.rate = 0.95;
        const voices = speech.getVoices().filter((voice) => voice.lang.startsWith("en"));
        words.voice = voices.find((voice) => /female|zira|hazel|susan|samantha|aria|sonia/i.test(voice.name)) || voices[0] || null;
        speech.speak(words);
    }
}

registry.category("actions").add("membership.gate", MembershipGate);
