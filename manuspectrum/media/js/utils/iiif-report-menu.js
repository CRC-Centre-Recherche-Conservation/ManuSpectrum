/*
 * Behaviour of the IIIF links menu on the resource report, served as a native
 * module (no webpack). Markup: `templates/includes/iiif_report_menu.htm`.
 *
 * Copy buttons (`[data-ms-copy-url]`) write their URL to the clipboard and
 * announce the outcome in `[data-ms-iiif-status]` (cleared, then written on the
 * next frame so a repeated message is announced again), with the texts the template
 * passes in `data-copied` and `data-failed`. Escape closes the open menu and
 * returns focus to its summary; a pointer press outside closes it.
 */
export function init(root) {
    const status = root.querySelector("[data-ms-iiif-status]");

    let latest = 0;

    function say(text) {
        if (!status) {
            return;
        }
        const turn = ++latest;
        status.textContent = "";
        if (!text) {
            return;
        }
        const write = () => {
            if (turn === latest) {
                status.textContent = text;
            }
        };
        if (typeof requestAnimationFrame === "function") {
            requestAnimationFrame(write);
        } else {
            setTimeout(write, 0);
        }
    }

    async function copy(url) {
        try {
            await navigator.clipboard.writeText(url);
            say(root.dataset.copied);
        } catch {
            say(root.dataset.failed);
        }
    }

    function onClick(event) {
        const button = event.target.closest("[data-ms-copy-url]");
        if (button && root.contains(button)) {
            copy(button.dataset.msCopyUrl);
        }
    }

    function onKeydown(event) {
        if (event.key === "Escape" && root.open) {
            root.open = false;
            root.querySelector("summary")?.focus();
        }
    }

    function onToggle() {
        if (root.open) {
            say("");
        }
    }

    function onOutside(event) {
        if (root.open && !root.contains(event.target)) {
            root.open = false;
        }
    }

    root.addEventListener("click", onClick);
    root.addEventListener("keydown", onKeydown);
    root.addEventListener("toggle", onToggle);
    document.addEventListener("pointerdown", onOutside);
    document.addEventListener("click", onOutside);

    return function destroy() {
        root.removeEventListener("click", onClick);
        root.removeEventListener("keydown", onKeydown);
        root.removeEventListener("toggle", onToggle);
        document.removeEventListener("pointerdown", onOutside);
        document.removeEventListener("click", onOutside);
    };
}

if (typeof document !== "undefined") {
    document
        .querySelectorAll("[data-ms-iiif-menu]")
        .forEach((root) => init(root));
}
