import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { effectScope, nextTick, ref } from "vue";

import { useDocumentTitle } from "@/manuspectrum/pages/AnalysisExplorer/composables/useDocumentTitle.ts";

import type { TitledScreen } from "@/manuspectrum/pages/AnalysisExplorer/composables/useDocumentTitle.ts";

const SERVER_TITLE = "Data Lab · Analyses, spectra and images — ManuSpectrum";

beforeEach(() => {
    document.title = SERVER_TITLE;
});

afterEach(() => {
    document.title = "";
});

function start(screen: TitledScreen, name: string | null = null) {
    const shown = ref<TitledScreen>(screen);
    const documentName = ref<string | null>(name);
    const scope = effectScope();
    scope.run(() =>
        useDocumentTitle(
            () => shown.value,
            () => documentName.value,
        ),
    );
    return { shown, documentName, scope };
}

describe("useDocumentTitle", () => {
    it("keeps the server title on the home screen", () => {
        const { scope } = start("home");
        expect(document.title).toBe(SERVER_TITLE);
        scope.stop();
    });

    it("titles each screen after itself", async () => {
        const { shown, scope } = start("results");
        expect(document.title).toBe("Results · Data Lab — ManuSpectrum");
        shown.value = "map";
        await nextTick();
        expect(document.title).toBe("Map & timeline · Data Lab — ManuSpectrum");
        shown.value = "compare";
        await nextTick();
        expect(document.title).toBe("Compare · Data Lab — ManuSpectrum");
        scope.stop();
    });

    it("names the document once its name is known", async () => {
        const { documentName, scope } = start("document");
        expect(document.title).toBe(SERVER_TITLE);
        documentName.value = "Paris, BnF, MS lat. 1";
        await nextTick();
        expect(document.title).toBe(
            "Paris, BnF, MS lat. 1 · Data Lab — ManuSpectrum",
        );
        scope.stop();
    });

    it("gives the server title back on the home screen and when the scope ends", async () => {
        const { shown, scope } = start("results");
        shown.value = "home";
        await nextTick();
        expect(document.title).toBe(SERVER_TITLE);
        shown.value = "compare";
        await nextTick();
        scope.stop();
        expect(document.title).toBe(SERVER_TITLE);
    });
});
