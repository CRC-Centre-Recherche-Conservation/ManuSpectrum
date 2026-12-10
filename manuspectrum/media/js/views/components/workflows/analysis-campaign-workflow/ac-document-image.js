/**
 * Analysis campaign workflow, step "Document": the panel that gives a Document
 * without an image its images, by photos (Arches' Image Service Manager route)
 * or by the address of a manifest. Decisions live in
 * `utils/analysis-campaign/document-image`.
 *
 * Params: `api` (the store's client), `runId()` (the saved run of the picked
 * Document, null before the step is saved), `documentName()`, `onAttached()`
 * (after the Document holds a manifest, so the step re-reads its image line).
 * The panel is shown while the Document holds none, or after this page
 * attached one.
 */
import ko from "knockout";
import { t, tv } from "utils/i18n";
import { plural } from "utils/measurement-files/messages";
import {
    addItems,
    checkSignatures,
    attachedLine,
    imageMegabytes,
    moveItem,
    photoReadiness,
    sendErrorText,
    sendPhotos,
    startedLine,
    stoppedLine,
} from "utils/analysis-campaign/document-image";
import { createUnloadGuard } from "utils/measurement-files/files-step";
import {
    bytesAnnouncement,
    bytesLine,
    percentOf,
    sizeText,
} from "utils/measurement-files/upload-progress";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-document-image.htm";

const CLOCK_MS = 1000;
const OFFERED = ["none", "started"];
let instances = 0;

const viewModel = function (params) {
    const self = this;
    const { api } = params;
    instances += 1;

    self.runId = params.runId;
    self.documentName = params.documentName;
    self.lacksImage = params.lacksImage || ko.observable(true);
    self.imageMb = params.imageMb || ko.observable(imageMegabytes());
    self.limitText = ko.pureComputed(() =>
        tv("acPhotoLimit", "JPEG, PNG or TIFF, {mb} MB at most each.", {
            mb: self.imageMb(),
        }),
    );
    self.inputId = `campaign-photo-input-${instances}`;
    self.creditId = `campaign-photo-credit-${instances}`;
    self.addressId = `campaign-photo-address-${instances}`;

    self.state = ko.observable("loading");
    self.door = ko.observable("photos");
    self.rows = ko.observableArray([]);
    self.refusals = ko.observableArray([]);
    self.credit = ko.observable("");
    self.rights = ko.observable(false);
    self.address = ko.observable("");
    self.errorText = ko.observable(null);
    self.hint = ko.observable(null);
    self.startedLine = ko.observable(null);
    self.attachedLine = ko.observable(null);
    self.sending = ko.observable(false);
    self.registering = ko.observable(false);
    self.stepText = ko.observable("");
    const bytes = ko.observable(null);
    const clock = ko.observable(0);

    let resume = { state: "none" };
    let transactionId = null;
    let disposed = false;
    let loads = 0;
    let startedAt = 0;
    let ticker = null;
    const guard = createUnloadGuard(window);
    const subscriptions = [];

    self.busy = ko.pureComputed(() => self.sending() || self.registering());
    const continuing = ko.observable(false);
    self.offered = ko.pureComputed(
        () => OFFERED.includes(self.state()) || continuing(),
    );
    self.shown = ko.pureComputed(
        () =>
            Boolean(self.runId()) &&
            (self.offered() || Boolean(self.attachedLine())),
    );
    self.bytesText = ko.pureComputed(() =>
        bytes() ? bytesLine(bytes(), clock()) : "",
    );
    self.announcement = ko.pureComputed(() => bytesAnnouncement(bytes()));
    self.percentNow = ko.pureComputed(() => percentOf(bytes()));
    self.percent = ko.pureComputed(() => `${percentOf(bytes())}%`);

    const itemsNow = () =>
        self.rows().map((row) => ({ ...row.item, name: row.name() }));

    self.nameLabel = (n) => tv("acPhotoName", "Name of photo {n}", { n });
    self.upLabel = (n) => tv("acPhotoUp", "Move photo {n} up", { n });
    self.downLabel = (n) => tv("acPhotoDown", "Move photo {n} down", { n });
    self.removeLabel = (n) => tv("acPhotoRemove", "Remove photo {n}", { n });
    self.sizeOf = (row) => sizeText(row.item.file.size);

    self.showPhotos = () => {
        self.errorText(null);
        self.door("photos");
    };
    self.showAddress = () => {
        self.errorText(null);
        self.door("address");
    };

    const read = async () => {
        loads += 1;
        const mine = loads;
        const id = self.runId();
        if (!id) {
            self.state("unknown");
            return;
        }
        let answer;
        try {
            answer = await api.documentManifest(id);
        } catch {
            answer = null;
        }
        if (disposed || mine !== loads) return;
        const state = answer && answer.state;
        transactionId = (answer && answer.transaction_id) || null;
        if (state === "started") {
            resume = { state: "started", manifest: answer.manifest };
            self.startedLine(startedLine({ views: answer.views || 0 }));
        } else {
            self.startedLine(null);
            if (state === "none") resume = { state: "none" };
        }
        self.state(
            ["none", "started", "attached"].includes(state) ? state : "unknown",
        );
    };

    self.pick = () => {
        const input = document.getElementById(self.inputId);
        if (input) input.click();
    };

    self.onPicked = (_model, event) => {
        const input = event.target;
        self.add(Array.from(input.files || []));
        input.value = "";
    };

    self.add = async (files) => {
        const checked = await checkSignatures(files);
        if (disposed) return;
        const before = self.rows().length;
        const { items, refused } = addItems(itemsNow(), checked.kept);
        for (const item of items.slice(before)) {
            self.rows.push({
                key: item.key,
                item,
                name: ko.observable(item.name),
            });
        }
        self.refusals([...checked.refused, ...refused]);
        self.hint(null);
    };
    self.pendingText = ko.pureComputed(() =>
        self.rows().length && !self.sending()
            ? plural(
                  self.rows().length,
                  "acPhotosPending",
                  "{n} photo is not sent yet: « Send the photos » sends it, or it is dropped when you leave this step.",
                  "{n} photos are not sent yet: « Send the photos » sends them, or they are dropped when you leave this step.",
              )
            : "",
    );

    self.move = (index, step) => {
        self.rows(moveItem(self.rows(), index, index + step));
    };
    self.remove = (index) => {
        self.rows.splice(index, 1);
    };

    const stopClock = () => {
        if (ticker !== null) clearInterval(ticker);
        ticker = null;
    };

    const holds = (line) => {
        self.attachedLine(line);
        self.state("attached");
        if (params.onAttached) params.onAttached();
    };

    const holdsNow = async () => {
        const answer = await api
            .documentManifest(self.runId())
            .catch(() => null);
        const views = (answer && answer.views) || 0;
        holds(attachedLine({ views, placeable: views }));
    };

    self.send = async () => {
        self.errorText(null);
        const check = photoReadiness({
            items: itemsNow(),
            credit: self.credit(),
            rights: self.rights(),
            started: resume.state === "started",
        });
        if (!check.ok) {
            self.hint(check.text);
            return;
        }
        self.hint(null);
        const total = self.rows().length;
        self.sending(true);
        guard.set(true);
        startedAt = Date.now();
        clock(0);
        ticker = setInterval(() => clock(Date.now() - startedAt), CLOCK_MS);
        const result = await sendPhotos({
            api,
            runId: self.runId(),
            items: itemsNow(),
            credit: self.credit(),
            title: self.documentName() || "",
            transactionId,
            state: resume,
            onBytes: (value) => bytes(value),
            onStep: (step) => self.stepText(stepLabel(step)),
            shouldStop: () => disposed,
        });
        stopClock();
        guard.set(false);
        if (disposed) return;
        self.sending(false);
        bytes(null);
        self.stepText("");
        self.rows.splice(0, result.sent);
        if (result.ok) {
            continuing(false);
            resume = { state: "attached", manifest: result.manifest };
            await holdsNow();
            return;
        }
        if (result.attached) {
            continuing(true);
            resume = { state: "attached", manifest: result.manifest };
            await holdsNow();
        } else if (result.manifest) {
            resume = { state: "started", manifest: result.manifest };
        }
        self.errorText(
            stoppedLine({
                error: result.error,
                attached: result.attached,
                sent: result.sent,
                total,
            }),
        );
        if (!result.attached) await read();
    };

    const stepLabel = (step) =>
        ({
            create: t("acPhotoStepCreate", "Creating the manifest…"),
            credit: t("acPhotoStepCredit", "Saving the credit…"),
            attach: t("acPhotoStepAttach", "Attaching it to the document…"),
            add: t("acPhotoStepAdd", "Adding the next photos…"),
        })[step] || "";

    self.useAddress = async () => {
        const url = self.address().trim();
        if (!url) return;
        self.errorText(null);
        self.registering(true);
        try {
            const answer = await api.attachManifest(self.runId(), { url });
            resume = { state: "attached", manifest: answer.manifest };
            self.address("");
            holds(attachedLine(answer));
        } catch (error) {
            self.errorText(sendErrorText(error));
        } finally {
            if (!disposed) self.registering(false);
        }
    };

    subscriptions.push(self.runId.subscribe(() => read()));
    subscriptions.push(
        self.rows.subscribe((rows) => {
            if (rows.length && params.onPending) params.onPending();
        }),
    );
    read();

    self.dispose = () => {
        disposed = true;
        self.limitText.dispose();
        stopClock();
        guard.dispose();
        subscriptions.forEach((subscription) => subscription.dispose());
        for (const computed of [
            self.busy,
            self.offered,
            self.shown,
            self.pendingText,
            self.bytesText,
            self.announcement,
            self.percentNow,
            self.percent,
        ]) {
            computed.dispose();
        }
    };
};

ko.components.register("ac-document-image", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
