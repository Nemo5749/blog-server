// Shared routing decision and cleanup for the three mutually exclusive page transitions:
//   C  雾中换景      in-site navigation where source and target scene keys differ
//   D  玻璃卡片展开  in-site navigation where the scene key is the same
//   G  暮色渐变      switching day/night on the current page (see theme.ts)
// Every other action (first load, reload, same-page anchors, filters, dialogs, downloads,
// external links, new tabs) keeps its native behaviour.

export type Kind = 'C' | 'D';

export const clamp = (t: number) => Math.max(0, Math.min(t, 1));
export const smooth = (t: number) => { const c = clamp(t); return c * c * (3 - 2 * c); };
export const ramp = (t: number, a: number, b: number) => smooth((t - a) / (b - a));
export const mix = (a: number, b: number, t: number) => a + (b - a) * t;

export const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
export const narrow = () => innerWidth <= 860;
export const isDark = () => document.documentElement.dataset.theme === 'dark';

/** Logical backdrop identity of a document. Unknown documents return undefined. */
export function sceneOf(doc: Document): string | undefined {
    return doc.documentElement.dataset.scene || undefined;
}

/** C for different known scenes, D for the same scene, null when either side is unknown. */
export function classify(from: Document, to: Document): Kind | null {
    const a = sceneOf(from), b = sceneOf(to);
    if (!a || !b) return null;
    return a === b ? 'D' : 'C';
}

/**
 * One live transition at a time. Starting a new one, a theme switch, a resize/rotation or a hidden
 * tab settles the current one immediately, so temporary layers never outlive their navigation.
 */
type Active = { kind: string; finish: () => void };
let active: Active | null = null;

export function claim(kind: string, finish: () => void) {
    settle();
    active = { kind, finish };
    document.documentElement.dataset.transition = kind;
    return () => {
        if (active?.finish !== finish) return false;
        active = null;
        delete document.documentElement.dataset.transition;
        return true;
    };
}

export function settle() {
    const current = active;
    active = null;
    delete document.documentElement.dataset.transition;
    current?.finish();
}

export function running(kind?: string) {
    return !!active && (!kind || active.kind === kind);
}

/** Run Web Animations by hand from one rAF clock so every layer shares the same progress. */
export class Timeline {
    private anims: Animation[] = [];
    constructor(readonly duration: number) {}
    add(el: Element | null | undefined, frames: Keyframe[], offset: number, span: number,
        easing = 'cubic-bezier(.24,.68,.26,1)', pseudoElement?: string) {
        if (!el) return;
        const a = el.animate(frames, {
            duration: span * this.duration, delay: offset * this.duration, fill: 'both', easing, pseudoElement,
        });
        a.pause();
        this.anims.push(a);
    }
    seek(t: number) { for (const a of this.anims) a.currentTime = clamp(t) * this.duration; }
    cancel() { for (const a of this.anims) a.cancel(); this.anims = []; }
}

/** Drive `draw(t)` from 0 to 1 over `duration` ms; resolves on completion, never rejects. */
export function play(duration: number, draw: (t: number) => void, signal: AbortSignal): Promise<void> {
    return new Promise(resolve => {
        const start = performance.now();
        let raf = 0;
        const stop = () => { cancelAnimationFrame(raf); resolve(); };
        signal.addEventListener('abort', stop, { once: true });
        const frame = (now: number) => {
            if (signal.aborted) return;
            const t = clamp((now - start) / duration);
            draw(t);
            if (t >= 1) { signal.removeEventListener('abort', stop); resolve(); }
            else raf = requestAnimationFrame(frame);
        };
        draw(0);
        raf = requestAnimationFrame(frame);
    });
}

/** Resolve once the image is decoded, or false on error/timeout; never blocks navigation for long. */
export function decoded(src: string | undefined, timeout = 900): Promise<HTMLImageElement | null> {
    if (!src) return Promise.resolve(null);
    return new Promise(resolve => {
        const img = new Image();
        let done = false;
        const end = (ok: boolean) => { if (done) return; done = true; clearTimeout(timer); resolve(ok ? img : null); };
        const timer = setTimeout(() => end(false), timeout);
        img.onerror = () => end(false);
        img.src = src;
        img.decode().then(() => end(true), () => end(img.complete && img.naturalWidth > 0));
    });
}

/** Move keyboard focus to the new page's main title without scrolling, as on a fresh load. */
export function focusMainTitle() {
    const h = document.querySelector<HTMLElement>('main h1, main .lake-title h1');
    if (!h) return;
    if (!h.hasAttribute('tabindex')) h.setAttribute('tabindex', '-1');
    h.focus({ preventScroll: true });
}

export function onSettleTriggers() {
    const stop = () => settle();
    addEventListener('resize', stop);
    addEventListener('orientationchange', stop);
    document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });
    matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change', stop);
}

/** Strip the parts of a page copy that must never exist twice: persisted nodes, media, live canvases. */
export function freeze(copy: HTMLElement) {
    // The live search box travels to its new place, so the copy must not show a second one.
    copy.querySelectorAll('[data-astro-transition-persist], canvas, dialog, script, template, audio, video, .find, [popover], #quiet-dock').forEach(n => n.remove());
    for (const el of [copy, ...copy.querySelectorAll<HTMLElement>('[id]')]) el.removeAttribute('id');
    copy.querySelectorAll<HTMLElement>('a, button, input, textarea, select').forEach(n => n.setAttribute('tabindex', '-1'));
    return copy;
}

/** Resolve after the next astro:page-load, so page scripts have bound to the live DOM before copies appear. */
export function afterPageLoad(signal: AbortSignal): Promise<void> {
    return new Promise(resolve => {
        const done = () => { document.removeEventListener('astro:page-load', done); resolve(); };
        document.addEventListener('astro:page-load', done, { once: true });
        signal.addEventListener('abort', done, { once: true });
    });
}
