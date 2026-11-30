import _ from "underscore";

/**
 * Plain text as the body of an Arches alert. `AlertViewModel` text is bound
 * with `html`, so every text handed to it goes through this one helper: the
 * markup characters are escaped (Underscore's `escape`) and a line break
 * becomes `<br>`.
 */
export const alertHtml = (text) =>
    _.escape(String(text ?? "")).replace(/\r?\n/g, "<br>");
