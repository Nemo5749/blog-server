// D · 玻璃卡片展开: in-site navigation between pages that share a scene key.
// The backdrop stays put. The glass card the visitor chose moves from its source rect to the matching
// card on the new page (FLIP on one decorative outline only), the shared title glides along its
// baseline, and the rest of the new page appears in two groups. Without a match, the new main
// container expands lightly from 98.5% and its content fades up 6 px.

import { Timeline, freeze, narrow, play } from './core';

const EASE_BOX = 'cubic-bezier(.22,1,.36,1)';

/** What D needs from the outgoing page, captured before the swap. */
export interface Snapshot {
    /** Top of the lake art on the old page, so a different crop on the new page eases in, not jumps. */
    lakeArtTop: number | null;
    shareRects: Map<string, { rect: DOMRect; radius: string; html?: string; font?: string; color?: string; copy?: HTMLElement }>;
    clickedKey: string | null;
    page: HTMLElement | null;
    tabRect: DOMRect | null;
    searchRect: DOMRect | null;
    back: boolean;
}

/** A frozen copy of a card's own content, laid out at its source size, without its glass (the outline draws that). */
function cardCopy(el: HTMLElement, rect: DOMRect) {
    const holder = document.createElement('div');
    holder.className = 'd-card-copy';
    holder.setAttribute('aria-hidden', 'true');
    holder.inert = true;
    const scope = document.createElement('div');
    scope.className = document.body.className;
    scope.style.cssText = `position:absolute;left:0;top:0;width:${rect.width}px;height:${rect.height}px;min-height:0;background:none`;
    const copy = freeze(el.cloneNode(true) as HTMLElement);
    copy.style.cssText += ';margin:0;width:100%;height:100%;box-sizing:border-box;background:none;border-color:transparent;box-shadow:none;-webkit-backdrop-filter:none;backdrop-filter:none';
    // The shared title has its own baseline ghost; drop it here so it never shows twice.
    copy.querySelectorAll('[data-share$=":title"], [data-share$=":name"], h1, h2 a').forEach(n => (n as HTMLElement).style.visibility = 'hidden');
    scope.appendChild(copy);
    holder.appendChild(scope);
    return holder;
}

const visible = (r: DOMRect) => r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;

export function snapshot(source: Element | null, back: boolean): Snapshot {
    const shareRects: Snapshot['shareRects'] = new Map();
    for (const el of document.querySelectorAll<HTMLElement>('main [data-share]')) {
        const rect = el.getBoundingClientRect();
        if (!visible(rect)) continue;
        const key = el.dataset.share!;
        if (shareRects.has(key)) continue; // one pair per key per document
        const cs = getComputedStyle(el);
        const isBox = /:(card|tile)$/.test(key);
        shareRects.set(key, { rect, radius: cs.borderRadius, html: key.endsWith(':title') || key.endsWith(':name') ? el.textContent ?? '' : undefined, font: cs.font, color: cs.color,
            copy: isBox ? cardCopy(el, rect) : undefined });
    }
    const clickedKey = source?.closest<HTMLElement>('[data-share]')?.dataset.share
        ?? source?.closest('.project-card')?.querySelector<HTMLElement>('[data-share$=":card"]')?.dataset.share
        ?? source?.closest('.tag-tiles a')?.getAttribute('data-share')
        ?? null;
    let page: HTMLElement | null = null;
    const body = document.querySelector<HTMLElement>('main .page-body');
    if (body) {
        page = document.createElement('div');
        page.className = 'd-old-page';
        page.setAttribute('aria-hidden', 'true');
        page.inert = true;
        const scope = document.createElement('div');
        scope.className = document.body.className;
        const r = body.getBoundingClientRect();
        scope.style.cssText = `position:absolute;left:${r.left}px;top:${r.top}px;width:${r.width}px;min-height:0;background:none`;
        const copy = freeze(body.cloneNode(true) as HTMLElement);
        copy.style.margin = '0';
        scope.appendChild(copy);
        page.appendChild(scope);
    }
    const lake = document.querySelector<HTMLElement>('.lake .landscape');
    const lakeArtTop = lake ? parseFloat(getComputedStyle(lake, '::before').top) : null;
    return {
        lakeArtTop, shareRects, clickedKey, page, back,
        tabRect: document.querySelector('#navigation a[aria-current]')?.getBoundingClientRect() ?? null,
        searchRect: (document.querySelector('.masthead[data-search-ready] .nav-search') ?? document.querySelector('.hero-search'))?.getBoundingClientRect() ?? null,
    };
}

/** Pick the shared card pair: the clicked card's key first, otherwise any card key visible on both pages. */
function pickPair(old: Snapshot) {
    const keys = [old.clickedKey?.replace(/:(title|name)$/, ':card').replace(/:name$/, ':tile'), ...old.shareRects.keys()]
        .filter((k): k is string => !!k && /:(card|tile)$/.test(k));
    for (const key of keys) {
        const from = old.shareRects.get(key);
        const el = document.querySelector<HTMLElement>(`main [data-share="${CSS.escape(key)}"]`);
        if (!from || !el) continue;
        const to = el.getBoundingClientRect();
        if (!visible(to)) continue;
        // Narrow re-flow or a huge size jump: a stretched outline would look wrong; use the plain path.
        if (narrow() && Math.abs(from.rect.width - to.width) > innerWidth * .5) continue;
        return { key, from, el, to };
    }
    return null;
}

export async function runCardExpand(old: Snapshot, signal: AbortSignal) {
    const pair = pickPair(old);
    const duration = pair
        ? (old.back ? (narrow() ? 240 : 300) : (narrow() ? 300 : 380))
        : (narrow() ? 200 : 240);
    const tl = new Timeline(duration);
    const layers: HTMLElement[] = [];
    if (old.page) {
        if (!old.page.isConnected) document.body.appendChild(old.page);
        layers.push(old.page);
        // Old non-shared parts fade over 0-20% (with a card) or 0-55% (without one), easing in so they
        // still cover the screen while the new content rises; the clicked card travels separately.
        tl.add(old.page, [{ opacity: 1 }, { opacity: 0 }], 0, pair ? .2 : .55, 'ease-in');
    }

    // Masthead: the current-page pill slides to the new tab at its own size.
    const tab = document.querySelector<HTMLElement>('#navigation a[aria-current]');
    const t1 = tab?.getBoundingClientRect(), t0 = old.tabRect;
    if (tab && t1 && t0 && t0.width && Math.abs(t0.x - t1.x) > 2 && innerWidth > 680) {
        const pill = document.createElement('div');
        pill.className = 'd-tab'; pill.setAttribute('aria-hidden', 'true');
        Object.assign(pill.style, { left: t1.left + 'px', top: t1.top + 'px', width: t1.width + 'px', height: t1.height + 'px' });
        document.body.appendChild(pill); layers.push(pill);
        tl.add(pill, [{ transform: `translateX(${t0.x - t1.x}px)`, width: t0.width + 'px' }, { transform: 'none', width: t1.width + 'px' }], 0, .55, EASE_BOX);
    }

    // Search: only when it changed place (home hero → masthead), position and width settle together.
    const search = document.querySelector<HTMLElement>(document.querySelector('.hero-search') ? '.hero-search' : '.nav-search');
    const s1 = search?.getBoundingClientRect(), s0 = old.searchRect;
    if (search && s0 && s1 && s1.width && Math.abs(s0.y - s1.y) > 10 && s0.bottom > 0) {
        tl.add(search, [{ transform: `translate(${s0.x - s1.x}px, ${s0.y - s1.y}px)`, width: s0.width + 'px' }, { transform: 'none', width: s1.width + 'px' }], 0, .78, EASE_BOX);
    }

    // The lake stays one continuous picture. Home and inner pages crop it differently (--feet), so
    // shift the same layer from the old crop to the new one with the card motion, never a second copy.
    const lake = document.querySelector<HTMLElement>('.lake .landscape');
    if (lake && old.lakeArtTop !== null) {
        const now = parseFloat(getComputedStyle(lake, '::before').top);
        const dy = old.lakeArtTop - now;
        if (Math.abs(dy) > 1) {
            tl.add(lake, [{ translate: `0 ${dy}px` }, { translate: '0 0' }], 0, .78, EASE_BOX);
        }
    }

    // Unpack container wrappers that hold frosted glass (.pane / .pane-glass / .pane-pill) children.
    // Animating opacity on a wrapper creates a CSS Backdrop Root that disables backdrop-filter on
    // every descendant glass card until opacity hits 1, causing a visible "card first, blur later" pop.
    const GLASS_SEL = '.pane, .pane-glass, .pane-pill, .author-card';
    function collectLeaves(root: HTMLElement): HTMLElement[] {
        if (root.matches('dialog, .hero-search, script, template')) return [];
        if (root.matches(GLASS_SEL) || !root.querySelector(GLASS_SEL)) return [root];
        const out: HTMLElement[] = [];
        for (const child of root.children) {
            if (child instanceof HTMLElement) out.push(...collectLeaves(child));
        }
        return out;
    }
    const pageBody = document.querySelector<HTMLElement>('main .page-body');
    const content = pageBody ? collectLeaves(pageBody) : [];
    if (pair) {
        // One decorative glass outline travels; the real card appears cleanly once the outline lands.
        const glass = document.createElement('div');
        glass.className = 'd-glass'; glass.setAttribute('aria-hidden', 'true');
        const { from, to, el } = pair;
        Object.assign(glass.style, { left: to.left + 'px', top: to.top + 'px', width: to.width + 'px', height: to.height + 'px' });
        document.body.appendChild(glass); layers.push(glass);
        const sx = from.rect.width / to.width, sy = from.rect.height / to.height;
        const endRadius = getComputedStyle(el).borderRadius;
        tl.add(glass, [
            { transform: `translate(${from.rect.left - to.left}px, ${from.rect.top - to.top}px) scale(${sx}, ${sy})`, borderRadius: from.radius, opacity: 1 },
            { transform: 'none', borderRadius: endRadius, opacity: 1, offset: .99 },
            { transform: 'none', borderRadius: endRadius, opacity: 0 },
        ], 0, .72, EASE_BOX);
        // Keep the real card crisp and short-faded as the outline lands (avoids long low-opacity blur ramp).
        tl.add(el, [{ opacity: 0 }, { opacity: 1 }], .50, .24, 'ease-out');
        const carry = from.copy;
        if (carry) {
            Object.assign(carry.style, { left: from.rect.left + 'px', top: from.rect.top + 'px', width: from.rect.width + 'px', height: from.rect.height + 'px' });
            document.body.appendChild(carry); layers.push(carry);
            const ox = to.left - from.rect.left, oy = to.top - from.rect.top;
            tl.add(carry, [{ transform: 'none' }, { transform: `translate(${ox}px, ${oy}px)` }], 0, .72, EASE_BOX);
            tl.add(carry, [{ opacity: 1 }, { opacity: 0 }], .34, .30, 'ease-in');
        }

        // Shared title moves along its baseline; a changed size or wrap cross-fades at the landing spot.
        const titleKey = pair.key.replace(/:(card|tile)$/, pair.key.startsWith('tag:') ? ':name' : ':title');
        const tFrom = old.shareRects.get(titleKey);
        const tEl = document.querySelector<HTMLElement>(`main [data-share="${CSS.escape(titleKey)}"]`);
        const tTo = tEl?.getBoundingClientRect();
        if (tFrom && tEl && tTo && visible(tTo)) {
            const ghost = document.createElement('div');
            ghost.className = 'd-title'; ghost.setAttribute('aria-hidden', 'true');
            ghost.textContent = tFrom.html ?? '';
            Object.assign(ghost.style, { left: tFrom.rect.left + 'px', top: tFrom.rect.top + 'px', font: tFrom.font ?? '', color: tFrom.color ?? '' });
            document.body.appendChild(ghost); layers.push(ghost);
            const dx = tTo.left - tFrom.rect.left, dy = tTo.bottom - tFrom.rect.bottom;
            tl.add(ghost, [{ transform: 'none', opacity: 1 }, { transform: `translate(${dx}px, ${dy}px)`, opacity: 1, offset: .8 }, { transform: `translate(${dx}px, ${dy}px)`, opacity: 0 }], .18, .42, EASE_BOX);
            tl.add(tEl, [{ opacity: 0 }, { opacity: 0, offset: .7 }, { opacity: 1 }], .18, .42, 'ease-out');
        }
        // Remaining leaf elements enter briskly (~130ms), never through a parent Backdrop Root.
        const gap = 20 / duration;
        content.filter(c => !c.contains(el) && !el.contains(c) && !c.matches('[data-share$=":card"], [data-share$=":tile"]')).forEach((c, i) => {
            tl.add(c, [{ opacity: 0, translate: '0 6px' }, { opacity: 1, translate: '0 0' }], .46 + (i > 2 ? gap : 0), .36, 'ease-out');
        });
    } else {
        // No shared card: reveal leaf glass cards directly with a crisp ~130ms fade-up (no parent opacity/scale).
        content.forEach((c, i) => {
            tl.add(c, [{ opacity: 0, translate: '0 6px' }, { opacity: 1, translate: '0 0' }], Math.min(.18, i * .03), .55, EASE_BOX);
        });
    }
    try {
        await play(duration, t => tl.seek(t), signal);
    } finally {
        tl.cancel();
        for (const l of layers) l.remove();
    }
}
