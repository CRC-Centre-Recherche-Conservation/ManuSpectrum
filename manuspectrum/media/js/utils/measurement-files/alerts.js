const ESCAPES = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
};

/**
 * Plain text as the body of an Arches alert. `AlertViewModel` text is bound
 * with `html`, so every text handed to it goes through this one helper: the
 * markup characters are escaped and a line break becomes `<br>`.
 */
export const alertHtml = (text) =>
    String(text ?? "")
        .replace(/[&<>"']/g, (char) => ESCAPES[char])
        .replace(/\r?\n/g, "<br>");

/**
 * The `alertOf(type, text, cancel)` of a plugin: shows an `AlertViewModel`
 * through `show(alert)` and resolves when it is dismissed.
 *
 * - `OK` resolves true, `Cancel` false;
 * - the × of the alert (`close`, which Arches binds to neither button)
 *   settles the promise as well: false for a question (`cancel` true), true
 *   for a notice, so a sequence waiting on it never stays pending.
 */
export const createAlertOf =
    ({ AlertViewModel, show, title }) =>
    (type, text, cancel) =>
        new Promise((resolve) => {
            const alert = new AlertViewModel(
                type,
                title,
                alertHtml(text),
                cancel ? () => resolve(false) : undefined,
                () => resolve(true),
            );
            const close = alert.close;
            alert.close = () => {
                close();
                // `ok` and `cancel` call `close` first and settle right after.
                Promise.resolve().then(() => resolve(!cancel));
            };
            show(alert);
        });

const FOCUSABLE = "button, [href], input, select, textarea";

/**
 * The undo report in a panel of its own: one `<li>` per line, written with
 * `textContent` (file and analysis names are other people's text), scrollable.
 * Resolves true when the user closes it (button, Escape, click outside); focus
 * goes back to where it was.
 */
export const showReport = ({ doc = document, title, lines, closeLabel }) =>
    new Promise((resolve) => {
        const opener = doc.activeElement;
        const back = doc.createElement("div");
        back.className = "mf-report-back";
        const panel = doc.createElement("div");
        panel.className = "mf-report";
        panel.setAttribute("role", "dialog");
        panel.setAttribute("aria-modal", "true");
        panel.setAttribute("aria-labelledby", "mf-report-title");
        panel.tabIndex = -1;
        const heading = doc.createElement("h4");
        heading.id = "mf-report-title";
        heading.className = "mf-report-title";
        heading.textContent = title;
        const list = doc.createElement("ul");
        list.className = "mf-report-lines";
        lines.forEach((line) => {
            const item = doc.createElement("li");
            item.textContent = line;
            list.appendChild(item);
        });
        const button = doc.createElement("button");
        button.type = "button";
        button.className = "btn btn-sm btn-primary";
        button.textContent = closeLabel;
        panel.append(heading, list, button);
        back.appendChild(panel);

        const finish = () => {
            doc.removeEventListener("keydown", onKey, true);
            back.remove();
            if (opener && opener.focus) opener.focus();
            resolve(true);
        };
        const onKey = (event) => {
            if (event.key === "Escape") {
                event.preventDefault();
                event.stopPropagation();
                finish();
            } else if (event.key === "Tab") {
                event.preventDefault();
                const items = [...panel.querySelectorAll(FOCUSABLE)];
                items[0].focus();
            }
        };
        button.addEventListener("click", finish);
        back.addEventListener("click", (event) => {
            if (event.target === back) finish();
        });
        doc.addEventListener("keydown", onKey, true);
        doc.body.appendChild(back);
        button.focus();
    });
