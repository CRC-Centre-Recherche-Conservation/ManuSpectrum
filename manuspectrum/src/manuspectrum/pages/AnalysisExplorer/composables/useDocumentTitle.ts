import { onScopeDispose, watch } from "vue";
import { useGettext } from "vue3-gettext";

import { useVocabulary } from "@/manuspectrum/pages/AnalysisExplorer/composables/useVocabulary.ts";

export type TitledScreen = "home" | "results" | "document" | "map" | "compare";

/**
 * Keeps `document.title` on the screen shown: « <screen> · Data Lab —
 * ManuSpectrum », with the document's name for a document screen. The home
 * screen, and a document whose name is not known yet, show the title the
 * server sent; it also comes back when the scope ends. Reads state only.
 */
export function useDocumentTitle(
    screen: () => TitledScreen,
    documentName: () => string | null,
): void {
    const { $gettext, interpolate } = useGettext();
    const { viewTitle } = useVocabulary();
    const serverTitle = document.title;

    function subject(name: TitledScreen): string | null {
        switch (name) {
            case "home":
                return null;
            case "results":
                return $gettext("Results");
            case "document":
                return documentName();
            case "map":
                return viewTitle("map");
            case "compare":
                return viewTitle("compare");
        }
    }

    watch(
        () => subject(screen()),
        (text) => {
            document.title = text
                ? interpolate(
                      $gettext("%{screen} · Data Lab — ManuSpectrum"),
                      { screen: text },
                      true,
                  )
                : serverTitle;
        },
        { immediate: true },
    );

    onScopeDispose(() => {
        document.title = serverTitle;
    });
}
