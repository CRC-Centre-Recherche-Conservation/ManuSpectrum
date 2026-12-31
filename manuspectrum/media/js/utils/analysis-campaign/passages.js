import { t } from "../i18n";

export const CAMPAIGN = "analysis-campaign-workflow";
export const MEASUREMENT_FILES = "measurement-files-workflow";
export const INTERPRETATIONS = "interpretations-workflow";

/**
 * The slugs of the workflow plugins the reader may open, from the `fields`
 * answer (`workflows`); none when the answer holds no list.
 */
export const workflowsOf = (fields) =>
    fields && Array.isArray(fields.workflows) ? fields.workflows : [];

/** Whether the server listed the workflow *slug* in *workflows*. */
export const listed = (workflows, slug) =>
    Array.isArray(workflows) && workflows.includes(slug);

/**
 * The link from a lab workflow to the campaign of a Document, in the shape of
 * the summary links, or null: no Document, or the campaign plugin is not in
 * `urls.workflows`. `urls` is `{plugin, workflows}`.
 */
export const campaignLink = (documentId, urls) =>
    documentId && listed(urls.workflows, CAMPAIGN)
        ? {
              key: "campaign",
              eyebrow: t("mfSumCtaContinue", "Continue"),
              label: t(
                  "acPassageCampaign",
                  "Create them in an analysis campaign",
              ),
              href: `${urls.plugin(CAMPAIGN)}?document=${encodeURIComponent(documentId)}`,
              external: false,
          }
        : null;
