// C · 雾中换景: in-site navigation between pages whose scene keys differ.
// Port of L6C.html (transitionField / begin / r.draw): the incoming backdrop is revealed through a
// low-resolution alpha mask built once from four fixed noise octaves, lowered where the target image
// is bright in its actual crop, and shaped by a per-scene reach profile. The outgoing page is a
// frozen snapshot that fades out in 0-154 ms; the new page content enters at 326-634 ms.

import { Timeline, clamp, freeze, isDark, mix, narrow, play, ramp, smooth } from './core';

const DESKTOP = 640, MOBILE = 480;

const hash = (x: number, y: number) => { const n = Math.sin(127.1 * x + 311.7 * y) * 43758.5453; return n - Math.floor(n); };
function noise(x: number, y: number) {
    const a = Math.floor(x), b = Math.floor(y), u = smooth(x - a), v = smooth(y - b);
    return mix(mix(hash(a, b), hash(a + 1, b), u), mix(hash(a, b + 1), hash(a + 1, b + 1), u), v);
}

type Profile = 'lake' | 'village' | 'pines' | 'soft';
const profileOf = (scene: string): Profile =>
    scene === 'lake-wide' ? 'lake' : scene === 'lakeside-village' ? 'village' : scene === 'moonlit-pines' ? 'pines' : 'soft';

/** Where the incoming art sits in the viewport, so luminance is sampled from its real crop. */
function artRect(doc: Document): { img: string; x: number; y: number; w: number; h: number; lightX: number; lightY: number } | null {
    const night = isDark();
    const post = doc.querySelector<HTMLElement>('.post-backdrop');
    if (post) {
        const src = night ? post.dataset.night : post.dataset.day;
        const stage = post.querySelector<HTMLElement>('.post-backdrop-stage');
        if (!src || !stage) return null;
        const r = stage.getBoundingClientRect();
        return { img: src, x: r.left, y: r.top, w: r.width, h: r.height, lightX: .39, lightY: .185 };
    }
    const lake = doc.querySelector<HTMLElement>('.lake .landscape');
    if (lake) {
        const art = getComputedStyle(lake, '::before');
        const w = parseFloat(art.width), h = parseFloat(art.height);
        const top = parseFloat(art.top) + parseFloat(lake.style.getPropertyValue('--lake-parallax') || '0');
        return { img: '/lake-wide.webp', x: (innerWidth - w) / 2, y: top, w, h, lightX: .518, lightY: .31 };
    }
    return null;
}

interface Field { render(t: number): void; remove(): void }

/**
 * A small copy of the target art (built at 320 px) for the luminance mask. Sampling the full 3840 px
 * image on the main thread took 50-80 ms and stalled C's first frames, so the old page vanished
 * faster than designed and the scenery stood alone for ~280 ms.
 */
export function lumaSrc(doc: Document): string | undefined {
    const post = doc.querySelector<HTMLElement>('.post-backdrop');
    if (post) return isDark() ? post.dataset.nightLuma : post.dataset.dayLuma;
    if (doc.querySelector('.landscape')) return '/lake-wide-luma.webp';
    return undefined;
}

/** Build the fixed reveal field for the new page's backdrop. Returns null to fall back to a fade. */
function transitionField(target: HTMLElement, scene: string, image: HTMLImageElement | null, source: HTMLImageElement | null): Field | null {
    if (!CSS.supports('mask-image', 'linear-gradient(black,transparent)') && !CSS.supports('-webkit-mask-image', 'linear-gradient(black,transparent)')) return null;
    const rect = artRect(document);
    if (!rect || !image?.naturalWidth || !source) return null;
    const W = innerWidth, H = innerHeight;
    const width = W < 700 ? 132 : 248, height = Math.min(286, Math.round(width * H / W));
    const mask = document.createElement('canvas'), veil = document.createElement('canvas');
    mask.width = veil.width = width; mask.height = veil.height = height;
    const ctx = mask.getContext('2d', { willReadFrequently: true }), fog = veil.getContext('2d');
    if (!ctx || !fog) return null;

    // Object-fit: cover inside the art box, matching the page's own crop.
    const scale = Math.max(rect.w / image.naturalWidth, rect.h / image.naturalHeight);
    const aw = image.naturalWidth * scale, ah = image.naturalHeight * scale;
    const ax = rect.x + (rect.w - aw) / 2, ay = rect.y + (rect.h - ah) / 2;
    ctx.drawImage(source, ax * width / W, ay * height / H, aw * width / W, ah * height / H);

    const night = isDark(), profile = profileOf(scene);
    const alpha = ctx.getImageData(0, 0, width, height), haze = fog.createImageData(width, height);
    const field = new Float32Array(width * height), a = alpha.data, d = haze.data;
    const lightX = clamp((ax + aw * rect.lightX) / W), lightY = clamp((ay + ah * rect.lightY) / H);
    for (let j = 0; j < field.length; j++) {
        const u = (j % width) / width, v = Math.floor(j / width) / height, k = j * 4;
        const lum = (a[k] * .21 + a[k + 1] * .72 + a[k + 2] * .07) / 255;
        let n = 0, f = 3.15;
        for (let octave = 0; octave < 4; octave++, f *= 2) n += noise((u * W / H + .38) * f, v * f + 1.82) * (.54 / 2 ** octave);
        // Village: a wide plane from the reflected sky. Pines: tall channels between trunks.
        // Lake: out from the water toward both banks. Unknown scenes: a soft luminance-led blend.
        const dist = Math.hypot((u - lightX) * .92, (v - lightY) * 1.14);
        const reach = profile === 'village' ? dist * .56 + v * .29
            : profile === 'pines' ? dist * .26 + v * .55 + noise(u * 18, v * 1.6) * .085
            : profile === 'lake' ? Math.abs(v - .55) * 1.45 + Math.abs(u - .5) * .28
            : dist * .4 + v * .2;
        field[j] = .15 + reach * .91 + .37 * (n - .5) - lum * (night ? .28 : .19);
        d[k] = night ? 158 : 255; d[k + 1] = night ? 186 : 236; d[k + 2] = night ? 201 : 204;
        a[k] = a[k + 1] = a[k + 2] = 255;
    }
    veil.className = 'c-haze';
    veil.setAttribute('aria-hidden', 'true');
    veil.style.height = '100lvh';
    target.after(veil);
    const edge = profile === 'pines' ? .126 : .16;
    // The mask is a data URL; reusing one string per frame avoids repeated style recalculation.
    return {
        render(t) {
            const threshold = mix(-.32, 1.43, t);
            for (let j = 0; j < field.length; j++) {
                const k = j * 4 + 3, value = smooth(.5 + (threshold - field[j]) / (2 * edge));
                a[k] = 255 * value; d[k] = (night ? 135 : 182) * value * (1 - value);
            }
            ctx.putImageData(alpha, 0, 0); fog.putImageData(haze, 0, 0);
            const url = `url("${mask.toDataURL()}")`;
            target.style.setProperty('mask-image', url);
            target.style.setProperty('-webkit-mask-image', url);
        },
        remove() {
            veil.remove();
            target.style.removeProperty('mask-image');
            target.style.removeProperty('-webkit-mask-image');
        },
    };
}

function visibleSearch() {
    return document.querySelector<HTMLElement>('.masthead[data-search-ready] .nav-search')
        ?? document.querySelector<HTMLElement>('.hero-search, .nav-search:not([inert])');
}

function searchPaint(label: HTMLElement) {
    const { backgroundColor, borderColor, borderRadius, boxShadow } = getComputedStyle(label);
    return { backgroundColor, borderColor, borderRadius, boxShadow };
}

/** Keep the article's body selectors and its route-local CSS alive for the outgoing frame.
 * The closed root also keeps the copy out of the incoming page's selectors and scripts. */
function mountArticleCopy(page: HTMLElement, copy: HTMLElement, main: HTMLElement) {
    const shadow = page.attachShadow({ mode: 'closed' });
    const style = document.createElement('style');
    style.textContent = [...document.styleSheets]
        .filter(sheet => !sheet.disabled && (!sheet.href || new URL(sheet.href).origin === location.origin))
        .flatMap(sheet => [...sheet.cssRules].map(rule => rule.cssText)).join('\n');
    const root = document.documentElement.cloneNode(false) as HTMLElement;
    const scope = document.body.cloneNode(false) as HTMLElement;
    const rect = main.getBoundingClientRect();
    root.style.background = 'transparent';
    scope.style.cssText = 'background:none;min-height:0';
    copy.style.cssText = `position:absolute;left:${rect.left}px;top:${rect.top}px;width:${rect.width}px;margin:0`;
    scope.append(copy);
    root.append(scope);
    shadow.append(style, root);
}

export interface Snapshot {
    backdrop: HTMLElement | null;
    page: HTMLElement | null;
    searchRect: DOMRect | null;
    searchPaint: ReturnType<typeof searchPaint> | null;
}

export function snapshot(): Snapshot {
    const body = document.body;
    const backdropSrc = document.querySelector<HTMLElement>('.lake .landscape, .post-page .post-backdrop, .hills .village');
    let backdrop: HTMLElement | null = null;
    if (backdropSrc) {
        backdrop = document.createElement('div');
        backdrop.className = 'c-old-backdrop';
        backdrop.setAttribute('aria-hidden', 'true');
        backdrop.style.background = getComputedStyle(body).background;
        backdrop.style.backgroundAttachment = 'fixed';
        const copy = freeze(backdropSrc.cloneNode(true) as HTMLElement);
        copy.style.position = 'absolute';
        // Pseudo-element art (the lake) only renders under body.lake; keep the class on the wrapper.
        const scope = document.createElement('div');
        scope.className = body.className;
        scope.style.cssText = 'position:absolute;inset:0;min-height:0;background:none';
        scope.appendChild(copy);
        backdrop.appendChild(scope);
    }
    // Foreground: a static copy of what is on screen, faded out over 0-154 ms.
    let page: HTMLElement | null = null;
    const main = document.querySelector<HTMLElement>('main');
    if (main) {
        page = document.createElement('div');
        page.className = 'c-old-page';
        page.setAttribute('aria-hidden', 'true');
        page.inert = true;
        const copy = main.cloneNode(true) as HTMLElement;
        // An opacity animation isolates backdrop-filter. Keep the article's own scenery
        // inside the fading copy so its glass samples the same pixels until it disappears.
        copy.querySelectorAll('.floating-player, .lake-player, .landscape').forEach(n => n.remove());
        freeze(copy);
        if (body.classList.contains('post-page')) {
            mountArticleCopy(page, copy, main);
        } else {
            const scope = document.createElement('div');
            scope.className = body.className;
            scope.style.cssText = `position:absolute;left:0;right:0;top:${-scrollY}px;min-height:0;background:none`;
            scope.appendChild(copy);
            page.appendChild(scope);
        }
    }
    const search = visibleSearch();
    const label = search?.querySelector('label');
    return {
        backdrop, page,
        searchRect: search?.getBoundingClientRect() ?? null,
        searchPaint: label ? searchPaint(label) : null,
    };
}

/** Run C on the freshly swapped page. Resolves when done or when the signal aborts. */
export async function runSceneChange(old: Snapshot, image: HTMLImageElement | null, source: HTMLImageElement | null, signal: AbortSignal) {
    const duration = narrow() ? MOBILE : DESKTOP;
    const scene = document.documentElement.dataset.scene ?? '';
    const target = document.querySelector<HTMLElement>('.lake .landscape, .post-page .post-backdrop');
    const layers: HTMLElement[] = [];
    // Copies go after the live page in document order, so page scripts that query the first match
    // (backdrop, lake motion, clock) always get the live element.
    for (const l of [old.backdrop, old.page]) if (l) { if (!l.isConnected) document.body.appendChild(l); layers.push(l); }

    // No usable target image yet: keep the new page readable and fade the backdrop in plainly.
    const field = target ? transitionField(target, scene, image, source) : null;
    const tl = new Timeline(duration);
    if (old.page) tl.add(old.page, [{ opacity: 1 }, { opacity: 0 }], 0, .24, 'ease-in');
    // The lake feathering exposes the body gradient. Let that gradient replace the old
    // scenery before the mask clears, rather than dropping the old image at cleanup.
    if (target?.matches('.landscape')) {
        tl.add(old.backdrop, [{ opacity: 1 }, { opacity: 0 }], .40, .22, 'ease-in-out');
    }

    // Keep the final layout height throughout. The centred field's left edge also moves as it widens.
    const search = visibleSearch();
    const label = search?.querySelector('label');
    const b = search?.getBoundingClientRect(), a = old.searchRect;
    if (search && label && a && b && a.bottom > 0 && b.bottom > 0 && b.width > 0) {
        const curve = 'cubic-bezier(.42,.03,.23,1)';
        const dx = a.x - b.x - (search.matches('.hero-search') ? (b.width - a.width) / 2 : 0);
        tl.add(search, [
            { transform: `translate(${dx}px, ${a.y - b.y}px)`, width: a.width + 'px', height: b.height + 'px' },
            { transform: 'none', width: b.width + 'px', height: b.height + 'px' },
        ], 0, .62, curve);
        tl.add(label, [
            { ...old.searchPaint, height: a.height + 'px' },
            { ...searchPaint(label), height: b.height + 'px' },
        ], 0, .62, curve);
    }

    // New content: animate leaf glass cards directly (NEVER parent wrappers like .article-body or
    // .end-twin, because opacity < 1 on a parent creates a CSS Backdrop Root that turns off
    // backdrop-filter on all child glass cards until the animation ends).
    const post = document.body.classList.contains('post-page');
    const home = document.body.classList.contains('lake-home');
    const groups = post
        ? [
            '.post-topbar, .post-header, .post-brief',
            '.view-switch, .chapter-capsule-details, .chapter-card:not([hidden]), .view-bridge, .end-twin .author-card, .continue-card',
            '.chapter-rail, .lake-foot',
        ]
        : [
            '.lake-back, .lake-title, .motto, .intro, .lake-player, .project-detail, .project-card, .tag-tiles > a',
            '.lake-heading, .lake-posts > li, .widgets > .pane, .sections.pane, .flowchart.pane, #history .pane, .song-tail, .lake-foot',
        ];

    // Finish the backdrop reveal mask by t = 0.62 and drop mask-image BEFORE glass cards enter
    // (0.62 -> 0.84, ~140ms), so every glass card samples the clean, unmasked backdrop from frame 1.
    groups.forEach((sel, j) => document.querySelectorAll<HTMLElement>(sel).forEach(el => {
        if (el.closest('.c-old-page, .card-pending')) return;
        // A fractional translation resamples a 1px glass edge as it lands. Fade the
        // homepage cards at their final coordinates and let the landscape carry the motion.
        const fixed = el.matches('.floating-player, .lake-foot, .chapter-rail') || (home && el.matches('.pane'));
        tl.add(
            el,
            fixed ? [{ opacity: 0 }, { opacity: 1 }] : [{ opacity: 0, translate: '0 6px' }, { opacity: 1, translate: '0 0' }],
            .62 + .035 * j,
            home ? .32 : .20,
            home ? 'ease-in-out' : 'cubic-bezier(.22,1,.36,1)',
        );
    }));
    document.querySelectorAll<HTMLElement>('.floating-player').forEach(el => tl.add(el, [{ opacity: 0 }, { opacity: 1 }], .62, .20));

    let fieldCleared = false;
    const draw = (t: number) => {
        tl.seek(t);
        const u = ramp(t, .05, .62);
        if (field) {
            if (u >= 1) {
                if (!fieldCleared) {
                    fieldCleared = true;
                    field.remove();
                }
            } else {
                field.render(u);
            }
        } else if (target) {
            target.style.opacity = String(u);
        }
    };
    try {
        await play(duration, draw, signal);
    } finally {
        tl.cancel();
        if (!fieldCleared) field?.remove();
        if (target) target.style.removeProperty('opacity');
        for (const l of layers) l.remove();
    }
}
