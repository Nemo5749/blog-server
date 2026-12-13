export function setupSearch(find: HTMLElement) {
    const input = find.querySelector('input')!;
    const results = find.querySelector<HTMLElement>('#results')!;
    const cleanup = new AbortController();
    const { signal } = cleanup;
    const home = document.body.classList.contains('lake-home');
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const desktop = matchMedia('(min-width: 861px) and (hover: hover) and (pointer: fine)');
    let timer = 0;
    let overSearch = false;
    const leaveQuiet = () => {
        clearTimeout(timer);
        document.body.classList.remove('quiet');
    };
    const canRest = () => home && overSearch && desktop.matches && !reduced.matches &&
        document.hasFocus() && scrollY === 0 && !input.value && results.hidden &&
        !document.querySelector(':popover-open, dialog[open], #menu-toggle[aria-expanded=true]') &&
        !find.contains(document.activeElement);

    function reset() {
        leaveQuiet();
        if (canRest()) timer = window.setTimeout(() => {
            if (canRest()) document.body.classList.add('quiet');
        }, 60000);
    }
    function close() {
        results.hidden = true;
        reset();
    }
    function filter() {
        const query = input.value.trim().toLowerCase();
        results.querySelectorAll<HTMLAnchorElement>('a').forEach(a => {
            a.hidden = !a.dataset.terms!.toLowerCase().includes(query);
        });
        results.querySelector('p')!.hidden = !!results.querySelector('a:not([hidden])');
        results.hidden = false;
        leaveQuiet();
    }
    input.onfocus = input.oninput = filter;
    find.onfocusout = e => { if (!find.contains(e.relatedTarget as Node)) close(); };
    document.addEventListener('keydown', e => {
        if (document.querySelector('dialog[open], :popover-open')) return;
        reset();
        if (e.key === 'Escape') {
            if (!results.hidden) input.focus();
            close();
            input.blur();
        } else if (e.key === '/' && !e.ctrlKey && !e.metaKey && document.activeElement !== input) {
            e.preventDefault();
            input.focus();
            filter();
        } else if (e.key === 'Enter' && e.target === input && !e.isComposing) {
            results.querySelector<HTMLAnchorElement>('a:not([hidden])')?.click();
        } else if (['ArrowDown','ArrowUp'].includes(e.key) && !results.hidden) {
            e.preventDefault();
            const links = [input, ...results.querySelectorAll<HTMLAnchorElement>('a:not([hidden])')];
            const pos = links.findIndex(n => n === document.activeElement);
            links[(pos + (e.key === 'ArrowDown' ? 1 : -1) + links.length) % links.length].focus();
        }
    }, { signal });
    if (home) {
        document.addEventListener('toggle', event => {
            if (event.target instanceof Element && event.target.matches('#ambient, #songs')) reset();
        }, { capture: true, signal });
        find.onpointerenter = e => { overSearch = e.pointerType === 'mouse'; reset(); };
        find.onpointerleave = () => { overSearch = false; reset(); };
        for (const type of ['scroll', 'blur', 'resize', 'pointerdown', 'wheel']) {
            window.addEventListener(type, reset, { signal, passive: true });
        }
        reduced.addEventListener('change', reset, { signal });
        document.querySelector('.quiet-toggle')?.addEventListener('click', () => {
            window.scrollTo({ top: 0, behavior: 'instant' });
            requestAnimationFrame(() => document.body.classList.add('quiet'));
        }, { signal });
    }
    document.addEventListener('astro:before-swap', () => { leaveQuiet(); cleanup.abort(); }, { once: true });
}
