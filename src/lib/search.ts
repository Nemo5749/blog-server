// NFKC folds full-width letters, digits and punctuation into their half-width forms.
const normalize = (text: string) => text.normalize('NFKC').toLowerCase();
const squash = (text: string) => normalize(text).replace(/\s+/g, '');

interface Section { slug: string; title: string; text: string }
interface Box { find: HTMLElement; input: HTMLInputElement; results: HTMLElement; close(): void; filter(): void }

// A box counts as usable when it is rendered and not tucked away (the masthead box on the home page
// stays inert until the hero search scrolls out of view).
const usable = (box: Box) => box.find.offsetParent !== null && !box.find.closest('[inert]');

// The slash key as Chinese input methods report it: full-width "／" in English mode with
// full-width punctuation, "、" in Chinese mode. Shift+/ ("?") and modifier chords are left alone.
const isSlash = (e: KeyboardEvent) =>
    !e.ctrlKey && !e.metaKey && !e.altKey
    && (e.key === '/' || e.key === '／' || (e.code === 'Slash' && e.key === '、'));

function setupBox(find: HTMLElement, signal: AbortSignal): Box {
    const input = find.querySelector('input')!;
    const results = find.querySelector<HTMLElement>('.search-results')!;
    const list = results.querySelector<HTMLElement>('.search-list')!;
    const empty = results.querySelector('p')!;
    const count = find.querySelector<HTMLElement>('.search-count')!;
    const status = find.querySelector<HTMLElement>('[role=status]')!;
    const prefix = find.dataset.search;
    // Every word must appear somewhere; spaces are ignored so "lite llm" and "ccswitch" still match.
    const options = [...results.querySelectorAll<HTMLAnchorElement>('a')].map((a, i) => {
        a.id = `${prefix}-option-${i}`;
        a.tabIndex = -1;
        const note = a.querySelector<HTMLElement>('small')!;
        const sections: Section[] = JSON.parse(a.dataset.sections || '[]')
            .map((s: Omit<Section, 'text'>) => ({ ...s, text: squash(s.title) }));
        return { a, note, href: a.getAttribute('href')!, text: squash(a.dataset.terms!), sections };
    });
    const cursor = document.createElement('span');
    cursor.className = 'search-cursor';
    cursor.setAttribute('aria-hidden', 'true');
    cursor.hidden = true;
    list.prepend(cursor);
    const reduce = matchMedia('(prefers-reduced-motion: reduce)');
    let motion: Animation | undefined;
    let visible: HTMLAnchorElement[] = [];
    let active = -1;
    // The last pointer position, so a scroll or re-filter under a still mouse doesn't steal the selection.
    let pointer = { x: -1, y: -1 };

    type Source = 'mouse' | 'keyboard' | 'filter' | 'open';
    function place(option: HTMLAnchorElement | undefined, source: Source) {
        // Measure the moving highlight before cancelling it, so fast sweeps can't build up a tail.
        const from = !cursor.hidden && (source === 'mouse' || source === 'keyboard')
            ? cursor.getBoundingClientRect() : null;
        motion?.cancel();
        cursor.classList.remove('is-muted');
        cursor.hidden = !option;
        if (!option) return;
        const row = option.getBoundingClientRect();
        cursor.style.top = `${option.offsetTop}px`;
        cursor.style.height = `${row.height}px`;
        if (reduce.matches || !row.height) return;
        if (!from) {
            motion = cursor.animate([{ opacity: 0 }, { opacity: 1 }], source === 'filter' ? 80 : 100);
            return;
        }
        const dy = from.top - row.top;
        const start = `translateY(${dy}px) scaleY(${from.height / row.height})`;
        if (Math.abs(dy) <= Math.max(row.height, from.height) + 4) {
            motion = cursor.animate([{ transform: start }, { transform: 'none' }], {
                duration: source === 'mouse' ? 120 : 140, easing: 'cubic-bezier(.22, 1, .36, 1)',
            });
        } else {
            // Change rows at zero opacity, without highlighting the rows crossed on the way.
            motion = cursor.animate([
                { transform: start, opacity: 1 }, { transform: start, opacity: 0, offset: .5 },
                { transform: 'none', opacity: 0, offset: .5 }, { transform: 'none', opacity: 1 },
            ], 90);
        }
    }
    function select(index: number, source: Source = 'keyboard') {
        visible[active]?.setAttribute('aria-selected', 'false');
        active = !results.hidden && visible.length ? (index + visible.length) % visible.length : -1;
        const option = visible[active];
        if (option) {
            option.setAttribute('aria-selected', 'true');
            if (source !== 'mouse') option.scrollIntoView({ block: 'nearest' });
            input.setAttribute('aria-activedescendant', option.id);
        } else input.removeAttribute('aria-activedescendant');
        place(option, source);
    }
    function close() {
        results.hidden = true;
        find.classList.remove('is-open');
        input.setAttribute('aria-expanded', 'false');
        select(-1);
        status.textContent = '';
    }
    function filter() {
        const words = squash(input.value) ? normalize(input.value).split(/\s+/).filter(Boolean) : [];
        visible[active]?.setAttribute('aria-selected', 'false');
        visible = [];
        for (const { a, note, href, text, sections } of options) {
            a.hidden = !words.every(word => text.includes(word));
            if (a.hidden) continue;
            visible.push(a);
            // Name the section that matched and link straight to it.
            const hit = words.length ? sections.find(s => words.some(word => s.text.includes(word))) : undefined;
            note.textContent = hit ? `命中小节 · ${hit.title}` : note.dataset.note!;
            a.href = hit ? `${href}#${hit.slug}` : href;
        }
        const opening = results.hidden;
        active = -1;
        empty.hidden = visible.length > 0;
        results.hidden = false;
        find.classList.add('is-open');
        input.setAttribute('aria-expanded', 'true');
        select(0, opening ? 'open' : 'filter');
        count.textContent = words.length ? `${visible.length} 条结果` : '';
        status.textContent = visible.length ? `找到 ${visible.length} 条` : '没有匹配的结果';
    }
    input.addEventListener('focus', filter, { signal });
    input.addEventListener('input', filter, { signal });
    find.addEventListener('focusout', e => { if (!find.contains(e.relatedTarget as Node)) close(); }, { signal });
    // Keep focus in the field while picking a result. The highlight follows the mouse only when it
    // actually moves, so keyboard scrolling and typing under a resting pointer keep their selection.
    results.addEventListener('mousedown', e => e.preventDefault(), { signal });
    results.addEventListener('pointermove', e => {
        if (e.pointerType !== 'mouse' || (e.clientX === pointer.x && e.clientY === pointer.y)) return;
        pointer = { x: e.clientX, y: e.clientY };
        const option = (e.target as Element).closest<HTMLAnchorElement>('a');
        const index = option ? visible.indexOf(option) : -1;
        if (index >= 0 && index !== active) select(index, 'mouse');
        else if (index >= 0) cursor.classList.remove('is-muted');
    }, { signal });
    results.addEventListener('pointerleave', e => {
        pointer = { x: -1, y: -1 };
        if (e.pointerType === 'mouse') cursor.classList.add('is-muted');
    }, { signal });
    input.addEventListener('keydown', e => {
        // keyCode 229 is the Enter or arrow that Safari sends while confirming an IME candidate.
        if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
        const openWithTab = e.key === 'Tab' && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey;
        if (e.key === 'Enter' || openWithTab) {
            const option = visible[active];
            if (results.hidden || !option) return;
            e.preventDefault();
            if (!e.repeat) option.click();
        } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            if (results.hidden) filter();
            else select(active + (e.key === 'ArrowDown' ? 1 : -1));
        }
    }, { signal });
    return { find, input, results, close, filter };
}

export function setupSearch() {
    const boxes = [...document.querySelectorAll<HTMLElement>('.find[data-search]')];
    if (!boxes.length) return;
    const cleanup = new AbortController();
    const { signal } = cleanup;
    const all = boxes.map(find => setupBox(find, signal));
    // Both boxes on a page carry the same query, so switching from one to the other keeps what was typed.
    for (const box of all) {
        box.input.addEventListener('input', () => {
            for (const other of all) if (other !== box) other.input.value = box.input.value;
        }, { signal });
    }
    document.addEventListener('keydown', e => {
        if (e.defaultPrevented || e.isComposing || e.keyCode === 229 || document.querySelector('dialog[open]')) return;
        const focused = all.find(box => box.find.contains(document.activeElement));
        if (e.key === 'Escape') {
            // An open popover (song list, ambient panel) takes Escape first.
            if (document.querySelector(':popover-open')) return;
            const open = focused ?? all.find(box => !box.results.hidden);
            if (!open) return;
            // Native search fields otherwise discard the query on Escape.
            e.preventDefault();
            open.close();
            open.input.blur();
        } else if (isSlash(e) && !focused) {
            const target = all.find(usable);
            if (!target) return;
            const editing = (e.target as Element).closest?.('input, textarea, select, [contenteditable]');
            if (editing) return;
            e.preventDefault();
            for (const panel of document.querySelectorAll<HTMLElement>(':popover-open')) panel.hidePopover();
            target.input.focus();
        }
    }, { signal });
    document.addEventListener('astro:before-swap', () => cleanup.abort(), { once: true });
}
