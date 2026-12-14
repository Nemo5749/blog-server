// The search bar stays in place while hovering. Only a pinned scene accepts dock input.
export function setupQuiet() {
    const { body } = document;
    const find = document.querySelector<HTMLElement>('.hero-search')!;
    const input = find.querySelector('input')!;
    const results = find.querySelector<HTMLElement>('.search-results')!;
    const toggle = find.querySelector<HTMLButtonElement>('#quiet-switch')!;
    const tip = find.querySelector<HTMLElement>('.quiet-tip')!;
    const dock = document.getElementById('quiet-dock')!;
    const menu = document.getElementById('menu-toggle')!;
    // Leave the shared ambient popover interactive inside the persistent player.
    const background = document.querySelectorAll<HTMLElement>(
        '.masthead, .motto, .intro, .lake-player .deck, .lake-player .water-switch, .journal, .recent-project, .song-tail, .lake-foot, #back-to-top'
    );
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const desktop = matchMedia('(min-width: 861px) and (min-height: 521px) and (hover: hover) and (pointer: fine)');
    const cleanup = new AbortController();
    const { signal } = cleanup;
    const hasPanel = () => !!document.querySelector(':popover-open, dialog[open]');
    let hovering = false;
    let timer = 0;
    let origin = 0;
    let returnTo: HTMLElement = toggle;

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
            results.hidden = true;
            if (origin) window.scrollTo({ top: 0, behavior: 'instant' });
        }
        body.dataset.quiet = mode;
        label(mode === 'auto' ? '固定静景，操作播放栏' : '退出静景');
        dock.inert = mode === 'auto';
        if (mode === 'fixed') toggle.focus({ preventScroll: true });
        background.forEach(el => el.inert = true);
    }

    function leave(search = false) {
        clearTimeout(timer);
        if (!body.dataset.quiet) return;
        const restore = body.dataset.quiet === 'fixed' && !search;
        delete body.dataset.quiet;
        dock.inert = true;
        background.forEach(el => el.inert = false);
        label('进入静景');
        if (restore) {
            window.scrollTo({ top: origin, behavior: 'instant' });
            (returnTo.offsetWidth ? returnTo : toggle).focus({ preventScroll: true });
        }
    }

    function eligible() {
        return !body.dataset.quiet && hovering && desktop.matches && !reduced.matches &&
            document.hasFocus() && !document.hidden && scrollY === 0 && !input.value && results.hidden &&
            document.activeElement !== input && !document.querySelector(':focus-visible') &&
            menu.getAttribute('aria-expanded') !== 'true' && !hasPanel();
    }
    function reset() {
        clearTimeout(timer);
        if (body.dataset.quiet === 'auto') leave();
        if (eligible()) timer = window.setTimeout(() => {
            if (eligible() && find.matches(':hover')) enter('auto');
        }, 60_000);
    }

    toggle.onclick = () => body.dataset.quiet === 'fixed' ? leave() : enter('fixed');
    document.querySelector('.quiet-toggle')!.addEventListener('click', () => enter('fixed', menu), { signal });
    find.onpointerenter = event => { hovering = event.pointerType === 'mouse'; reset(); };
    find.onpointerleave = () => { hovering = false; reset(); };
    input.addEventListener('focus', () => leave(true), { signal });
    document.addEventListener('keydown', event => {
        if (!body.dataset.quiet || hasPanel() || event.isComposing) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            leave();
        } else if (event.key === 'Tab' && body.dataset.quiet === 'auto') leave();
    }, { signal, capture: true });

    // A light-dismiss click closes the popover first, without also leaving the scene.
    let dismiss = false;
    document.addEventListener('pointerdown', event => {
        dismiss = body.dataset.quiet === 'fixed' && !hasPanel() &&
            !(event.target as Element).closest('.hero-search, #quiet-dock, #ambient');
    }, { signal, capture: true });
    document.addEventListener('click', event => {
        if (dismiss && event.detail && body.dataset.quiet === 'fixed') leave();
        dismiss = false;
    }, { signal });
    document.addEventListener('toggle', event => {
        if (event.target instanceof Element && event.target.matches('#ambient, #songs, dialog')) reset();
    }, { capture: true, signal });
    for (const type of ['scroll', 'wheel', 'blur', 'resize']) {
        window.addEventListener(type, reset, { passive: true, signal });
    }
    document.addEventListener('visibilitychange', reset, { signal });
    reduced.addEventListener('change', reset, { signal });
    document.addEventListener('astro:before-swap', () => {
        // The radio persists across Astro navigations, including history back.
        leave(true);
        cleanup.abort();
    }, { once: true });
}
