// One routing decision per navigation, shared by C and D.
//
// astro:before-preparation   remember the trigger element and whether this is a back/forward move
// astro:before-swap          compare the current and target documents' scene keys, snapshot the old
//                            page for the chosen transition, and pre-decode the target backdrop
// astro:after-swap           start the chosen transition on the new DOM (Astro has already restored
//                            history scroll or scrolled to the top)
// astro:page-load            nothing to do; the transition clears itself when it ends
//
// Unknown scenes, reduced motion, same-page navigations and anything Astro itself does not route
// (new tabs, downloads, external links, modified clicks) keep the native behaviour.

import { afterPageLoad, claim, classify, decoded, focusMainTitle, isDark, onSettleTriggers, reducedMotion, settle, type Kind } from './core';
import { runCardExpand, snapshot as snapCard, type Snapshot as CardSnap } from './card-expand';
import { lumaSrc, runSceneChange, snapshot as snapScene, type Snapshot as SceneSnap } from './scene-change';
import { toggleTheme } from './theme';

/**
 * Between the swap and astro:page-load the old page must stay visible, but its DOM copies must not be in
 * the document yet. A shadow root hides them from document.querySelector while still rendering them.
 */
function coverWithPicture(layers: (HTMLElement | null)[]) {
    const host = document.createElement('div');
    host.className = 'transition-cover';
    host.setAttribute('aria-hidden', 'true');
    host.inert = true;
    const shadow = host.attachShadow({ mode: 'closed' });
    // The copies need the page's styles inside the shadow root to look the same.
    for (const sheet of document.querySelectorAll<HTMLLinkElement | HTMLStyleElement>('link[rel=stylesheet], style')) shadow.appendChild(sheet.cloneNode(true));
    const html = document.createElement('div');
    html.dataset.theme = document.documentElement.dataset.theme ?? '';
    html.className = 'transition-cover-root';
    for (const l of layers) if (l) html.appendChild(l);
    shadow.appendChild(html);
    document.body.appendChild(host);
    return {
        remove() {
            // Hand the real layers back to the document for the transition, then drop the cover.
            for (const l of layers) if (l) document.body.appendChild(l);
            host.remove();
        },
    };
}

type Pending =
    | { kind: 'C'; snap: SceneSnap; image: Promise<[HTMLImageElement | null, HTMLImageElement | null]> }
    | { kind: 'D'; snap: CardSnap };

let trigger: Element | null = null;
let traverse = false;
let pending: Pending | null = null;
let navToken = 0;

function targetBackdropSrc(doc: Document): string | undefined {
    const post = doc.querySelector<HTMLElement>('.post-backdrop');
    if (post) return isDark() ? post.dataset.night : post.dataset.day;
    if (doc.querySelector('.landscape')) return '/lake-wide.webp';
    return undefined;
}

function samePage(from: URL, to: URL) {
    return from.pathname === to.pathname && from.search === to.search;
}

export function install() {
    if ((window as unknown as { __cdg?: boolean }).__cdg) return;
    (window as unknown as { __cdg?: boolean }).__cdg = true;
    onSettleTriggers();

    document.addEventListener('astro:before-preparation', event => {
        // A newer navigation replaces any running one: only the last target animates.
        settle();
        pending = null;
        trigger = event.sourceElement ?? null;
        traverse = event.navigationType === 'traverse';
    });

    document.addEventListener('astro:before-swap', event => {
        pending = null;
        const from = new URL(location.href), to = event.to;
        if (reducedMotion() || samePage(from, to)) return;
        const kind: Kind | null = classify(document, event.newDocument);
        if (!kind) return;
        // A theme switch that is still dimming finishes now; the transition uses the final theme.
        settle();
        if (kind === 'C') {
            // Only a homepage article card gets the longer reading transition.
            const row = !traverse && event.newDocument.body.classList.contains('post-page')
                ? trigger?.closest<HTMLElement>('.lake-home .lake-posts .post-row') : null;
            // The full image decides when C may start (a ready backdrop); the small copy feeds the mask.
            pending = { kind, snap: snapScene(row), image: Promise.all([decoded(targetBackdropSrc(event.newDocument)), decoded(lumaSrc(event.newDocument))]) };
        } else {
            pending = { kind, snap: snapCard(trigger, traverse) };
        }
    });

    document.addEventListener('astro:after-swap', () => {
        const job = pending;
        pending = null;
        if (!job) return;
        const token = ++navToken;
        const ac = new AbortController();
        const release = claim(job.kind, () => ac.abort());
        const done = () => {
            release();
            if (token === navToken && !traverse) focusMainTitle();
        };
        // The new page is hidden behind the transition's first frame until page scripts have bound
        // (astro:page-load), so no snapshot copy is ever seen by them.
        const root = document.documentElement;
        root.setAttribute('data-transition-hold', job.kind === 'C' && job.snap.reading ? 'reading' : '');
        // C/D own this page's entry. The mark lives on the swapped-in body, so the lake pages' own
        // page-enter animation never replays when the transition ends, and the next page starts clean.
        document.querySelector('main .page-body')?.setAttribute('data-entered', '');
        // Keep the old page on screen from the first frame after the swap, so no frame shows neither page
        // while C decodes its target image. Page scripts bind on astro:page-load and must never see these
        // copies, so they wait outside the document until that event, shown through a static picture.
        const keep = job.kind === 'C' ? [job.snap.backdrop, job.snap.page] : [job.snap.page];
        const cover = coverWithPicture(keep);
        const drop = () => { cover.remove(); for (const l of keep) l?.remove(); };
        const ready = afterPageLoad(ac.signal);
        // runSceneChange / runCardExpand set up their timeline and draw frame 0 synchronously, so the
        // hold can be lifted right after they are called: the animations now own the content opacity.
        const start = (fn: () => Promise<void>) => {
            if (token !== navToken || ac.signal.aborted) { drop(); root.removeAttribute('data-transition-hold'); return undefined; }
            const p = fn();
            cover.remove();
            root.removeAttribute('data-transition-hold');
            return p;
        };
        const run = job.kind === 'C'
            ? Promise.all([job.image, ready]).then(([[img, src]]) => start(() => runSceneChange(job.snap, img, src, ac.signal)))
            : ready.then(() => start(() => runCardExpand(job.snap, ac.signal)));
        run.finally(() => root.removeAttribute('data-transition-hold'));
        run.catch(drop);
        // Any failure leaves the native page in place with no temporary layers.
        Promise.resolve(run).catch(() => {}).finally(done);
    });

    // G replaces the plain toggle in BaseLayout; capture phase so the old handler sees a settled theme.
    document.addEventListener('click', event => {
        const btn = (event.target as Element | null)?.closest('#theme-toggle');
        if (!btn) return;
        event.stopImmediatePropagation();
        toggleTheme();
    }, true);
}
