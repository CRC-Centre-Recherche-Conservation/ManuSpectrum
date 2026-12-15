/*
 * Behaviour of the IIIF links menu on the resource report, served as a native
 * module (no webpack). Markup: `templates/includes/iiif_report_menu.htm`.
 *
 * Copy buttons (`[data-ms-copy-url]`) write their URL to the clipboard. The
 * button's icon shows the outcome (check or warning) for `FEEDBACK_MS`, and the
 * outcome is announced to screen readers in the visually hidden
 * `[data-ms-iiif-status]` (cleared, then written on the next frame so a repeated
 * message is announced again), with the texts the template passes in
 * `data-copied` and `data-failed`. Escape closes the open menu and
 * returns focus to its summary; a pointer press outside closes it.
 */
export const FEEDBACK_MS = 2000;

const ICON = "fa-clipboard";
const OUTCOME_ICONS = { copied: "fa-check", failed: "fa-exclamation-triangle" };

export function init(root) {
    const status = root.querySelector("[data-ms-iiif-status]");
    const timers = new Map();

    let latest = 0;

    function say(text) {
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
        requestAnimationFrame(write);
    }

    function show(button, outcome) {
        const icon = button.querySelector("i");
        clearTimeout(timers.get(button));
        icon.classList.remove(ICON, ...Object.values(OUTCOME_ICONS));
        icon.classList.add(OUTCOME_ICONS[outcome]);
        timers.set(
            button,
            setTimeout(() => {
                icon.classList.remove(OUTCOME_ICONS[outcome]);
                icon.classList.add(ICON);
                timers.delete(button);
            }, FEEDBACK_MS),
        );
        say(root.dataset[outcome]);
    }

    async function copy(button) {
        try {
            await navigator.clipboard.writeText(button.dataset.msCopyUrl);
            show(button, "copied");
        } catch {
            show(button, "failed");
        }
    }

    function onClick(event) {
        const button = event.target.closest("[data-ms-copy-url]");
        if (button) {
            copy(button);
        }
    }

    function onKeydown(event) {
        if (event.key === "Escape" && root.open) {
            root.open = false;
            root.querySelector("summary").focus();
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
        timers.forEach((timer) => clearTimeout(timer));
        timers.clear();
        root.removeEventListener("click", onClick);
        root.removeEventListener("keydown", onKeydown);
        root.removeEventListener("toggle", onToggle);
        document.removeEventListener("pointerdown", onOutside);
        document.removeEventListener("click", onOutside);
    };
}

document.querySelectorAll("[data-ms-iiif-menu]").forEach((root) => init(root));
