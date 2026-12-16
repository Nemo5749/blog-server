// Auto-enters quiet (immersion) mode after 30s when the pointer is not hovering any card
// and the visitor is not typing or searching in any search box.
// Manual toggle pins the scene ('fixed') so the bottom dock & ambient controls stay interactive.
export function setupQuiet() {
    const { body } = document;
    const find = document.querySelector<HTMLElement>('.hero-search')!;
    const searchInputs = [...document.querySelectorAll<HTMLInputElement>('.find input')];
    const searchResults = [...document.querySelectorAll<HTMLElement>('.find .search-results')];
    const toggle = find.querySelector<HTMLButtonElement>('#quiet-switch')!;
    const tip = find.querySelector<HTMLElement>('.quiet-tip')!;
    const dock = document.getElementById('quiet-dock')!;
    const menu = document.getElementById('menu-toggle')!;
    // Leave the shared ambient popover interactive inside the persistent player.
    const background = document.querySelectorAll<HTMLElement>(
        '.masthead, .motto, .intro, .lake-player .deck, .lake-player .water-switch, .journal, .recent-project, .song-tail, .lake-foot, #back-to-top'
    );
    const CARD_SEL = '.pane, .masthead-inner, .find, .song-tail, #quiet-dock, #ambient, #songs, dialog';
    const IDLE_MS = 30_000;
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const desktop = matchMedia('(min-width: 861px) and (min-height: 521px) and (hover: hover) and (pointer: fine)');
    const cleanup = new AbortController();
    const { signal } = cleanup;
    const hasPanel = () => !!document.querySelector(':popover-open, dialog[open]');

    let onCard = false;
    let composing = false;
    let lastX: number | null = null;
    let lastY: number | null = null;
    let enterX: number | null = null;
    let enterY: number | null = null;
    let timer = 0;
    let origin = 0;
    let returnTo: HTMLElement = toggle;

    function isSearchingOrEditing() {
        if (composing) return true;
        const active = document.activeElement;
        if (
            active instanceof HTMLInputElement ||
            active instanceof HTMLTextAreaElement ||
            active instanceof HTMLSelectElement ||
            (active instanceof HTMLElement && active.isContentEditable)
        ) {
            return true;
        }
        return searchInputs.some(el => el.value.length > 0) || searchResults.some(el => !el.hidden);
    }

    function label(text: string) {
        toggle.setAttribute('aria-label', text);
        tip.textContent = text;
    }

    function enter(mode: 'auto' | 'fixed', trigger: HTMLElement = toggle) {
        clearTimeout(timer);
        if (hasPanel()) return;
        if (!body.dataset.quiet) {
            origin = scrollY;
            returnTo = trigger;
            searchResults.forEach(r => r.hidden = true);
            if (origin) window.scrollTo({ top: 0, behavior: 'instant' });
        }
        body.dataset.quiet = mode;
        enterX = lastX;
        enterY = lastY;
        label(mode === 'auto' ? '固定静景，操作播放栏' : '退出静景');
        dock.inert = mode === 'auto';
        if (mode === 'fixed') toggle.focus({ preventScroll: true });
        background.forEach(el => el.inert = true);
    }

    function leave(search = false) {
        clearTimeout(timer);
        if (!body.dataset.quiet) return;
        const wasFixed = body.dataset.quiet === 'fixed';
        delete body.dataset.quiet;
        dock.inert = true;
        background.forEach(el => el.inert = false);
        label('进入静景');
        if (!search && origin) {
            window.scrollTo({ top: origin, behavior: 'instant' });
        }
        if (wasFixed && !search) {
            (returnTo.offsetWidth ? returnTo : toggle).focus({ preventScroll: true });
        }
        schedule();
    }

    function eligible() {
        return !body.dataset.quiet && !onCard && !isSearchingOrEditing() && desktop.matches && !reduced.matches &&
            document.hasFocus() && !document.hidden && !document.querySelector(':focus-visible') &&
            menu.getAttribute('aria-expanded') !== 'true' && !hasPanel();
    }

    function schedule() {
        clearTimeout(timer);
        if (eligible()) {
            timer = window.setTimeout(() => {
                if (eligible()) enter('auto');
            }, IDLE_MS);
        }
    }

    function reset(wakeAuto = true) {
        clearTimeout(timer);
        if (wakeAuto && body.dataset.quiet === 'auto') {
            leave();
            return;
        }
        schedule();
    }

    toggle.onclick = () => body.dataset.quiet === 'fixed' ? leave() : enter('fixed');
    document.querySelector('.quiet-toggle')!.addEventListener('click', () => enter('fixed', menu), { signal });

    // Track whether the cursor is hovering any card; when off cards & not searching for 30s, enter auto quiet mode.
    document.addEventListener('pointermove', event => {
        if (event.pointerType !== 'mouse') return;
        lastX = event.clientX;
        lastY = event.clientY;

        if (body.dataset.quiet === 'auto') {
            const moved = enterX === null || enterY === null || Math.hypot(lastX - enterX, lastY - enterY) > 12;
            if (moved && !(event.target as Element | null)?.closest('#quiet-switch')) {
                leave();
            }
            return;
        }

        const nowOnCard = !!(event.target as Element | null)?.closest(CARD_SEL);
        if (nowOnCard !== onCard) {
            onCard = nowOnCard;
            schedule();
        }
    }, { passive: true, signal });

    document.documentElement.addEventListener('pointerleave', () => {
        if (onCard) {
            onCard = false;
            schedule();
        }
    }, { signal });

    for (const el of searchInputs) {
        el.addEventListener('focus', () => {
            if (body.dataset.quiet) leave(true);
            else clearTimeout(timer);
        }, { signal });
        el.addEventListener('blur', () => queueMicrotask(schedule), { signal });
        el.addEventListener('input', () => schedule(), { signal });
        el.addEventListener('compositionstart', () => { composing = true; clearTimeout(timer); }, { signal });
        el.addEventListener('compositionend', () => { composing = false; schedule(); }, { signal });
    }
    for (const box of document.querySelectorAll<HTMLElement>('.find')) {
        box.addEventListener('focusout', () => queueMicrotask(schedule), { signal });
    }

    document.addEventListener('keydown', event => {
        if (event.isComposing) return;
        if (body.dataset.quiet) {
            if (hasPanel()) return;
            if (event.key === 'Escape') {
                event.preventDefault();
                leave();
            } else if (event.key === 'Tab' && body.dataset.quiet === 'auto') {
                leave();
            }
            return;
        }
        reset(false);
    }, { signal, capture: true });

    // A light-dismiss click closes the popover first, without also leaving the scene.
    let dismiss = false;
    document.addEventListener('pointerdown', event => {
        if (body.dataset.quiet === 'auto') {
            if (!(event.target as Element).closest('#quiet-switch')) leave();
            return;
        }
        dismiss = body.dataset.quiet === 'fixed' && !hasPanel() &&
            !(event.target as Element).closest('.hero-search, #quiet-dock, #ambient');
        if (!body.dataset.quiet) reset(false);
    }, { signal, capture: true });
    document.addEventListener('click', event => {
        if (dismiss && event.detail && body.dataset.quiet === 'fixed') leave();
        dismiss = false;
    }, { signal });
    document.addEventListener('toggle', event => {
        if (event.target instanceof Element && event.target.matches('#ambient, #songs, dialog')) reset(false);
    }, { capture: true, signal });
    for (const type of ['scroll', 'wheel', 'blur', 'focus', 'resize']) {
        window.addEventListener(type, () => reset(type !== 'focus'), { passive: true, signal });
    }
    document.addEventListener('visibilitychange', () => reset(false), { signal });
    reduced.addEventListener('change', () => reset(true), { signal });
    document.addEventListener('astro:before-swap', () => {
        // The radio persists across Astro navigations, including history back.
        leave(true);
        cleanup.abort();
    }, { once: true });

    // Start the initial 30s countdown when the cursor is not on a card and no search input is active.
    schedule();
}
