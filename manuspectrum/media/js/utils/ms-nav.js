// Shared nav behaviour for the homepage + About pages:
// glass-scroll header, mobile drawer, and the About dropdown (hover + click + keyboard).
/** Class on the header once this script runs: `_ms-chrome.scss` keys the About dropdown's CSS hover/focus default on its absence. */
export const NAV_JS_CLASS = 'ms-nav--js';
/** Class on the header while the mobile drawer is open: it raises the header above the drawer. */
export const MENU_OPEN_CLASS = 'ms-header--menu-open';

/**
 * The skip link moves the focus to `<main>` without a history entry or a hash
 * change. `<main>` is focusable only for that move: its tabindex goes away on
 * the next blur, so a click on plain text never lands the focus on it. A
 * modified or non-primary click keeps the link's own behaviour.
 */
function initSkipLink() {
    const link = document.querySelector('.ms-skip-link');
    if (!link) return;
    link.addEventListener('click', (e) => {
        if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
        const main = document.getElementById('ms-main');
        if (!main) return;
        e.preventDefault();
        main.setAttribute('tabindex', '-1');
        main.addEventListener('blur', () => main.removeAttribute('tabindex'), { once: true });
        main.focus();
    });
}

export default function initMsNav() {
    initSkipLink();
    const header = document.getElementById('ms-header');
    if (header) {
        header.classList.add(NAV_JS_CLASS);
        const onScroll = () => header.classList.toggle('scrolled', window.scrollY > 80);
        window.addEventListener('scroll', onScroll, { passive: true });
        onScroll();
    }

    // Mobile drawer
    const hamburger = document.getElementById('ms-hamburger');
    const mobileNav = document.getElementById('ms-mobile-nav');
    if (hamburger && mobileNav) {
        const isOpen = () => mobileNav.classList.contains('open');
        // The drawer starts under the header (`--ms-header-h`), so the menu
        // button stays visible and clickable above it.
        const placeDrawer = () => {
            if (header) mobileNav.style.setProperty('--ms-header-h', `${header.offsetHeight}px`);
        };
        const setDrawer = (open) => {
            if (open) placeDrawer();
            mobileNav.classList.toggle('open', open);
            hamburger.classList.toggle('active', open);
            if (header) header.classList.toggle(MENU_OPEN_CLASS, open);
            // The hamburger is a disclosure button: its expanded state has to be
            // exposed, otherwise screen readers announce it as a plain button.
            hamburger.setAttribute('aria-expanded', String(open));
            document.body.style.overflow = open ? 'hidden' : '';
        };
        hamburger.addEventListener('click', () => {
            const open = !isOpen();
            setDrawer(open);
            if (open) {
                mobileNav.scrollTop = 0;
                const first = mobileNav.querySelector('a, button');
                if (first) first.focus({ preventScroll: true });
            }
        });
        mobileNav.querySelectorAll('a').forEach((a) => a.addEventListener('click', () => setDrawer(false)));
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && isOpen()) {
                setDrawer(false);
                hamburger.focus();
            }
        });
        // A resize can widen the page past the breakpoint that hides the menu
        // button (the drawer then hides too, with the page still locked) or
        // change the header's height; so does the end of the header's
        // padding transition when the drawer opened during it.
        window.addEventListener('resize', () => {
            if (!isOpen()) return;
            if (getComputedStyle(hamburger).display === 'none') setDrawer(false);
            else placeDrawer();
        });
        if (header) {
            header.addEventListener('transitionend', (e) => {
                if (e.target === header && isOpen()) placeDrawer();
            });
        }
        const mToggle = mobileNav.querySelector('.ms-mobile-nav-group-toggle');
        const mGroup = document.getElementById('ms-mobile-about');
        if (mToggle && mGroup) {
            mToggle.addEventListener('click', () => {
                const open = mGroup.classList.toggle('open');
                mToggle.setAttribute('aria-expanded', String(open));
            });
        }
    }

    // Desktop About dropdown
    const dd = document.getElementById('ms-about-dropdown');
    if (dd) {
        const toggle = dd.querySelector('.ms-nav-dropdown-toggle');
        const menu = dd.querySelector('.ms-nav-dropdown-menu');
        const setOpen = (open) => {
            dd.classList.toggle('open', open);
            toggle.setAttribute('aria-expanded', String(open));
        };
        const hoverCapable = window.matchMedia('(hover: hover) and (pointer: fine)').matches;

        toggle.addEventListener('click', (e) => {
            e.stopPropagation();
            // On a mouse, moving to the toggle ALWAYS fires `mouseenter` first,
            // which opens the panel — so a plain toggle here inverted that and the
            // menu shut again. The effect was that clicking "About" never opened
            // anything; only hovering did. A mouse click therefore only ever
            // opens (hover-out, Esc and outside-click still close it).
            // `detail === 0` marks a keyboard-synthesised click, which gets no
            // preceding mouseenter and so must keep toggling.
            const fromKeyboard = e.detail === 0;
            if (hoverCapable && !fromKeyboard) setOpen(true);
            else setOpen(!dd.classList.contains('open'));
        });

        // Hover-to-open is a pointer affordance only. On touch, the emulated
        // `mouseenter` fires first and opens the panel, then the `click` above
        // toggles it straight back shut — a tap appeared to do nothing.
        if (hoverCapable) {
            dd.addEventListener('mouseenter', () => setOpen(true));
            dd.addEventListener('mouseleave', () => {
                // Don't yank the panel out from under a keyboard user whose focus
                // is still inside it just because the pointer drifted away.
                if (!dd.contains(document.activeElement)) setOpen(false);
            });
        }

        document.addEventListener('click', (e) => {
            if (!dd.contains(e.target)) setOpen(false);
        });
        dd.addEventListener('focusout', () => {
            // Fires before focus lands; defer so document.activeElement is current.
            setTimeout(() => {
                if (!dd.contains(document.activeElement)) setOpen(false);
            }, 0);
        });
        dd.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') { setOpen(false); toggle.focus(); }
        });
        // Arrow-key navigation across the links (a convenience on top of Tab —
        // this is a disclosure of plain links, not a role="menu" widget).
        const items = Array.from(menu.querySelectorAll('a'));
        menu.addEventListener('keydown', (e) => {
            const i = items.indexOf(document.activeElement);
            if (e.key === 'ArrowDown') { e.preventDefault(); (items[i + 1] || items[0]).focus(); }
            if (e.key === 'ArrowUp') { e.preventDefault(); (items[i - 1] || items[items.length - 1]).focus(); }
        });
    }
}
