import { t, tv } from "../i18n";
import { plural } from "../measurement-files/messages";
import { phase } from "../measurement-files/run-state";
import { rowCode } from "./cells";
import { stateOf } from "./image-list";
import { createdCounts, deleteWarning, undoReportLines } from "./messages";
import {
    CAMPAIGN,
    INTERPRETATIONS,
    MEASUREMENT_FILES,
    listed,
} from "./passages";
import { whereTo } from "./run";

const NAMES_SHOWN = 4;

const STEP_TITLES = {
    data: () => t("acStepData", "Data"),
    create: () => t("acStepCreate", "Review and create"),
};

const WRITTEN = (run) => run && run.state === "written";

const analysesCreated = (n) =>
    plural(n, "acSumCreated", "{n} analysis created", "{n} analyses created");
const completed = (n) =>
    plural(
        n,
        "acSumCompleted",
        "{n} analysis completed",
        "{n} analyses completed",
    );

const namesLine = (names) =>
    names.slice(0, NAMES_SHOWN).join(", ") +
    (names.length > NAMES_SHOWN ? "…" : "");

/**
 * The hero of a written campaign: `{title, document, pill}`. The title counts
 * the analyses created and those completed (`created`, `completed` of the
 * report); the pill warns when a row or a file failed or a file was held back.
 * Null for a run not written or without a report.
 */
export const heroOf = (run, report, documentName) => {
    if (!WRITTEN(run) || !report) return null;
    const warning = (report.failed || 0) + (report.held || 0) > 0;
    return {
        title: `${analysesCreated(report.created || 0)}, ${completed(report.completed || 0)}`,
        document: documentName || "",
        pill: {
            warning,
            label: warning
                ? t("mfSumPillWarn", "With warnings")
                : t("mfSumPillDone", "Done"),
        },
    };
};

/**
 * The metrics of a written campaign, `{key, value, label, tone}`: the
 * resources it created (`report.resources`), the files it added, the rows and
 * files that failed, and, only when some, the image manifests and images the
 * report counts (`manifests`, `images`) and the files left out because their
 * analysis already holds one.
 */
export const metrics = (report) => {
    const counts = createdCounts(report && report.resources);
    const files = (report && report.files) || 0;
    const failed = (report && report.failed) || 0;
    const out = [
        {
            key: "analyses",
            value: counts.analyses,
            label: plural(
                counts.analyses,
                "acSumMetricAnalyses",
                "analysis created",
                "analyses created",
            ),
            tone: "primary",
        },
        {
            key: "components",
            value: counts.components,
            label: plural(
                counts.components,
                "acSumMetricComponents",
                "component created",
                "components created",
            ),
            tone: "plain",
        },
        {
            key: "samples",
            value: counts.samples,
            label: plural(
                counts.samples,
                "acSumMetricSamples",
                "sample created",
                "samples created",
            ),
            tone: "plain",
        },
        {
            key: "files",
            value: files,
            label: plural(
                files,
                "acSumMetricFiles",
                "file added",
                "files added",
            ),
            tone: "plain",
        },
        {
            key: "failed",
            value: failed,
            label: t("mfSumMetricErrors", "errors"),
            tone: "alert",
        },
    ];
    const manifests = (report && report.manifests) || 0;
    const images = (report && report.images) || 0;
    if (manifests > 0) {
        out.push({
            key: "manifests",
            value: manifests,
            label: plural(
                manifests,
                "acSumMetricManifests",
                "image manifest created",
                "image manifests created",
            ),
            tone: "plain",
        });
    }
    if (images > 0) {
        out.push({
            key: "images",
            value: images,
            label: plural(
                images,
                "acSumMetricImages",
                "image published",
                "images published",
            ),
            tone: "plain",
        });
    }
    const held = (report && report.held) || 0;
    if (held > 0) {
        out.push({
            key: "held",
            value: held,
            label: plural(
                held,
                "acSumMetricHeld",
                "file not attached",
                "files not attached",
            ),
            tone: "warn",
        });
    }
    return out;
};

/** A position, or the decision « no position »: only a row still to place lacks one. */
const hasPosition = (row) => stateOf(row) !== "to_place";

const failedName = (row) => {
    const label = row.error && row.error.label;
    const name = rowCode(row);
    if (name && label) return `${name} (${label})`;
    return name || label || "";
};

/**
 * What is left to complete, `{key, text}` lines: the analyses the campaign
 * created that hold no position (`rows` of `GET rows`, `resources` and `report`
 * of `GET report`), the analyses created on the whole document
 * (`whole_document`), the rows that failed, named with their reason, the
 * files held back and the notes written in the run's language only
 * (`to_translate`, plain text: the summary's footer offers the table). A line is absent when its count
 * is zero. The line without a position carries `step: "image"` when
 * `whereTo(run, "image")` does not send the image step elsewhere.
 */
export const remains = ({ rows, resources, report, run }) => {
    const byId = new Map((rows || []).map((row) => [row.id, row]));
    const unplaced = (resources || []).filter(
        (found) =>
            found.model === "analysis" &&
            found.action === "created" &&
            byId.has(found.row) &&
            !hasPosition(byId.get(found.row)),
    ).length;
    const failed = (rows || []).filter((row) => row.state === "failed");
    const held = (report && report.held) || 0;
    const wholeDocument = (report && report.whole_document) || 0;
    const lines = [];
    if (unplaced > 0) {
        lines.push({
            key: "no_position",
            text: plural(
                unplaced,
                "acSumNoPosition",
                "{n} analysis without a position",
                "{n} analyses without a position",
            ),
            ...(run && whereTo(run, "image") === null ? { step: "image" } : {}),
        });
    }
    if (wholeDocument > 0) {
        lines.push({
            key: "whole_document",
            text: plural(
                wholeDocument,
                "acSumWholeDocument",
                "{n} analysis observes the whole document, not a component",
                "{n} analyses observe the whole document, not a component",
            ),
        });
    }
    if (failed.length > 0) {
        lines.push({
            key: "failed",
            text: plural(
                failed.length,
                "acSumFailedRows",
                "{n} measurement not recorded: {list}",
                "{n} measurements not recorded: {list}",
                { list: namesLine(failed.map(failedName)) },
            ),
        });
    }
    if (held > 0) {
        lines.push({
            key: "held",
            text: plural(
                held,
                "acSumHeld",
                "{n} file not attached: already on its analysis",
                "{n} files not attached: already on their analysis",
            ),
        });
    }
    const toTranslate = (report && report.to_translate) || 0;
    if (toTranslate > 0) {
        lines.push({
            key: "to_translate",
            text: plural(
                toTranslate,
                "acSumToTranslate",
                "{n} note to translate",
                "{n} notes to translate",
            ),
        });
    }
    return lines;
};

/**
 * The publishing block from the run (`drafts` and `can_publish` of a written
 * run): `{kind: "button", label}` for a reviewer, `{kind: "sentence", text}`
 * naming the role for anyone else (or when `refused`, the server's 403), null
 * when no draft is left.
 */
export const publishView = (run, refused = false) => {
    const drafts = run && run.drafts;
    if (!drafts) return null;
    if (run.can_publish && !refused) {
        return {
            kind: "button",
            label: plural(
                drafts,
                "acSumPublish",
                "Publish this draft",
                "Publish these {n} drafts",
            ),
        };
    }
    return {
        kind: "sentence",
        text: t(
            "acSumReviewerOnly",
            "Only a member of the « Resource Reviewer » group can publish these drafts.",
        ),
    };
};

/** What `POST publish` answered (`{published, left}`), as sentences. */
export const publishedLines = (answer) => {
    const lines = [
        plural(
            (answer && answer.published) || 0,
            "acSumPublished",
            "{n} draft published",
            "{n} drafts published",
        ),
    ];
    if (answer && answer.left > 0) {
        lines.push(
            plural(
                answer.left,
                "acSumPublishLeft",
                "{n} left as it was",
                "{n} left as they were",
            ),
        );
    }
    return lines;
};

/**
 * The links of the summary, `{key, eyebrow, label, href, external, download}`:
 * the document sheet, its curves in the Data Lab, the measurement files that
 * arrive later, the interpretations, another campaign and the table of the
 * created analyses. `urls` is `{resourceReport, explorer, plugin, csv,
 * workflows}`; without a document only the campaign and the table are
 * offered, without `csv` no table. The later files, the interpretations and
 * another campaign each appear only when `workflows` (the `fields` answer's
 * list) holds their plugin.
 */
export const links = (documentId, urls) => {
    const out = [];
    if (documentId) {
        const id = encodeURIComponent(documentId);
        out.push(
            {
                key: "document",
                eyebrow: t("mfSumCtaOpen", "Open"),
                label: t("mfSumCtaDocument", "The document record"),
                href: urls.resourceReport + documentId,
                external: true,
            },
            {
                key: "curves",
                eyebrow: t("mfSumCtaSee", "See"),
                label: t("mfSumCtaCurves", "Spectra in the Data Lab"),
                href: `${urls.explorer}?doc=${id}`,
                external: true,
            },
        );
        if (listed(urls.workflows, MEASUREMENT_FILES)) {
            out.push({
                key: "files",
                eyebrow: t("mfSumCtaContinue", "Continue"),
                label: t("acSumCtaFiles", "Add further measurement files"),
                href: `${urls.plugin(MEASUREMENT_FILES)}?document=${id}`,
                external: false,
            });
        }
        if (listed(urls.workflows, INTERPRETATIONS)) {
            out.push({
                key: "interpretations",
                eyebrow: t("mfSumCtaContinue", "Continue"),
                label: t("acSumCtaInterpretations", "Create interpretations"),
                href: `${urls.plugin(INTERPRETATIONS)}?document=${id}`,
                external: false,
            });
        }
    }
    if (listed(urls.workflows, CAMPAIGN)) {
        out.push({
            key: "again",
            eyebrow: t("mfSumCtaContinue", "Continue"),
            label: t("acSumCtaAgain", "Start another campaign"),
            href: urls.plugin(CAMPAIGN),
            external: false,
        });
    }
    if (urls.csv) {
        out.push({
            key: "csv",
            eyebrow: t("acSumCtaDownload", "Download"),
            label: t("acSumCtaCsv", "Table of the created analyses (CSV)"),
            href: urls.csv,
            external: false,
            download: true,
        });
    }
    return out;
};

const MODEL_WORDS = {
    component: () => t("acSumModelComponent", "Component"),
    sample: () => t("acSumModelSample", "Sample"),
};
const MODEL_TITLES = {
    component: (n) =>
        plural(n, "acComponents", "{n} component", "{n} components"),
    sample: (n) => plural(n, "acSamples", "{n} sample", "{n} samples"),
};

const DRAFT_WORDS = {
    analysis: (n) => plural(n, "acAnalyses", "{n} analysis", "{n} analyses"),
    ...MODEL_TITLES,
};

/**
 * What the records a campaign created are, counted by model (`resources` of
 * `GET report`), as one sentence (« 6 analyses, 2 samples »); `""` when it
 * created none. It sits under the button that publishes them.
 */
export const draftsBreakdown = (resources) =>
    Object.entries(DRAFT_WORDS)
        .map(([model, word]) => [
            (resources || []).filter(
                (found) => found.model === model && found.action === "created",
            ).length,
            word,
        ])
        .filter(([count]) => count > 0)
        .map(([count, word]) => word(count))
        .join(", ");

/**
 * The Components and Samples the campaign created, one group each when any:
 * `{model, title, items: [{id, label, href}]}`, in the order the report lists
 * them. A name the reader may not see is `""`: the model's word stands alone.
 * `urls` is `{resourceReport}`.
 */
export const resourceLinks = (resources, urls) =>
    Object.keys(MODEL_WORDS)
        .map((model) => {
            const items = (resources || [])
                .filter(
                    (found) =>
                        found.model === model && found.action === "created",
                )
                .map((found) => ({
                    id: found.id,
                    label: found.name || MODEL_WORDS[model](),
                    href: urls.resourceReport + found.id,
                }));
            return {
                model,
                title: MODEL_TITLES[model](items.length),
                items,
            };
        })
        .filter((group) => group.items.length > 0);

const NOTES = {
    writing: () =>
        tv(
            "acSumStillWriting",
            "The campaign is still being created. Return to the « {step} » step to follow its progress.",
            { step: STEP_TITLES.create() },
        ),
    review: () =>
        tv(
            "acSumNotWritten",
            "The campaign has not been created yet. Create it at the « {step} » step.",
            { step: STEP_TITLES.create() },
        ),
    toData: () =>
        tv(
            "acSumNotReady",
            "The campaign is not ready to be created yet. Return to the « {step} » step.",
            { step: STEP_TITLES.data() },
        ),
};

/**
 * Why the summary is not final, `{step, stepLabel?, text}`, from the run or the
 * error of reading it: a run to move on names the step (`step` key and the
 * label of its button); one being deleted, deleted or gone has no step. Null
 * for a written run and for a failure that says nothing about the run.
 */
export const phaseNote = (runOrError) => {
    const state = phase(runOrError);
    if (state === "written" || state === null) return null;
    if (state === "undoing") {
        return {
            step: null,
            text: t("acSumUndoing", "This campaign is being deleted."),
        };
    }
    if (state === "undone") {
        return {
            step: null,
            text: t("acSumUndone", "This campaign has been deleted."),
        };
    }
    if (state === "gone") {
        return {
            step: null,
            text: t(
                "acSumGone",
                "This campaign no longer exists on the server.",
            ),
        };
    }
    const to = whereTo({ state }, "summary");
    return {
        step: to.step,
        stepLabel: tv("acSumGoTo", "Go to « {step} »", {
            step: STEP_TITLES[to.step](),
        }),
        text: to.step === "create" ? NOTES[state]() : NOTES.toData(),
    };
};

/**
 * What an undone campaign shows, `{warning, lines}`: the lines of the undo
 * report (removed, kept, failed) and whether something was kept or failed.
 */
export const undoneView = (report) => ({
    warning: Boolean(
        report && ((report.kept || []).length > 0 || (report.failed || 0) > 0),
    ),
    lines: report ? undoReportLines(report) : [],
});

/**
 * What « Delete » will do to a written campaign, as sentences: what it
 * removes (`messages.deleteWarning` on the resources created) and, when the campaign
 * published images (`report.manifests`), what happens to them.
 */
export const deleteNotes = (report) => [
    deleteWarning({ created: createdCounts(report && report.resources) }),
    ...(report && report.manifests > 0
        ? [
              t(
                  "acSumKeepsImages",
                  "« Delete » removes the records, files and images this campaign published with its analyses. The image server may keep a cached copy for some time. A manifest is kept when a view carries an annotation, when another record uses it or when it has been modified since: the report names it and gives the reason.",
              ),
          ]
        : []),
];
