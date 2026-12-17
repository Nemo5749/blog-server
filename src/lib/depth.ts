const STORAGE_KEY = 'blog-depth';
const TOP_ZONE_RATIO = 0.25;
const MAX_BLUR_PX = 1.2;
const MAX_FADE = 0.25;
const FULL_SELECTOR = '.lake-posts > li.post-row, .recent-project .project-card';
const HALF_SELECTOR = '.intro, .widgets .activity, .widgets .tag-panel';
const TARGET_SELECTOR = `${FULL_SELECTOR}, ${HALF_SELECTOR}`;

type DepthMode = 'on' | 'off';

interface TargetEntry {
    el: HTMLElement;
    subtle: boolean;
    lastFilter: string;
    lastOpacity: string;
}

let activeCleanup: (() => void) | null = null;

function readSavedDepth(): DepthMode | null {
    try {
        const saved = localStorage.getItem(STORAGE_KEY);
        if (saved === 'on' || saved === 'off') return saved;
    } catch {}
    return null;
}

function resolveDepth(fallback?: string): DepthMode {
    const saved = readSavedDepth();
    if (saved) return saved;
    if (fallback === 'on' || fallback === 'off') return fallback;
    try {
        if (matchMedia('(prefers-reduced-motion: reduce)').matches) return 'off';
    } catch {}
    return 'on';
}

export function syncDepthButton() {
    const button = document.getElementById('depth-toggle');
    if (!button) return;
    const on = document.documentElement.dataset.depth === 'on';
    button.setAttribute('aria-pressed', String(on));
    button.title = on ? '景深模式：已开启（点击关闭）' : '景深模式：已关闭（点击开启）';
}

export function setupDepth() {
    activeCleanup?.();
    activeCleanup = null;

    if (!document.body.classList.contains('lake-home')) return;

    const root = document.documentElement;
    const button = document.getElementById('depth-toggle');
    const fullCards = [...document.querySelectorAll<HTMLElement>(FULL_SELECTOR)];
    const halfCards = [...document.querySelectorAll<HTMLElement>(HALF_SELECTOR)];
    const entries: TargetEntry[] = [
        ...fullCards.map(el => ({ el, subtle: false, lastFilter: '', lastOpacity: '' })),
        ...halfCards.map(el => ({ el, subtle: true, lastFilter: '', lastOpacity: '' })),
    ];
    const targetSet = new Set(entries.map(entry => entry.el));

    const ac = new AbortController();
    const { signal } = ac;
    const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');

    let enabled = resolveDepth(root.dataset.depth) === 'on';
    let raf = 0;
    let readyRaf = 0;
    let toggleTimer = 0;
    let engagedEl: HTMLElement | null = null;

    function clearEntry(entry: TargetEntry) {
        if (entry.lastFilter !== '') {
            entry.el.style.removeProperty('--depth-filter');
            entry.lastFilter = '';
        }
        if (entry.lastOpacity !== '') {
            entry.el.style.removeProperty('--depth-opacity');
            entry.lastOpacity = '';
        }
    }

    function clearAll() {
        for (const entry of entries) {
            clearEntry(entry);
            entry.el.removeAttribute('data-depth-selected');
            entry.el.removeAttribute('data-depth-engaged');
        }
        engagedEl = null;
    }

    function setEngaged(el: HTMLElement | null) {
        if (engagedEl === el) return;
        engagedEl?.removeAttribute('data-depth-engaged');
        engagedEl = el;
        engagedEl?.setAttribute('data-depth-engaged', '');
    }

    function syncSelection() {
        if (!enabled) return;
        const sel = window.getSelection();
        const hasText = Boolean(sel && !sel.isCollapsed && sel.rangeCount > 0 && sel.toString().length > 0);
        for (const entry of entries) {
            let selected = false;
            if (hasText && sel) {
                try {
                    selected = sel.containsNode(entry.el, true);
                } catch {
                    const anchor = sel.anchorNode;
                    const focus = sel.focusNode;
                    selected = Boolean(
                        (anchor && entry.el.contains(anchor)) || (focus && entry.el.contains(focus))
                    );
                }
            }
            entry.el.toggleAttribute('data-depth-selected', selected);
        }
    }

    function applyDepth() {
        if (!enabled) return;
        const vh = window.innerHeight;
        if (vh <= 0) return;

        const topZone = vh * TOP_ZONE_RATIO;
        const isMobile = window.innerWidth <= 860;

        // Batch DOM geometry reads before style writes to avoid layout thrashing.
        const rects = entries.map(entry => entry.el.getBoundingClientRect());

        for (let i = 0; i < entries.length; i++) {
            const entry = entries[i];
            const rect = rects[i];
            if (rect.width <= 0 || rect.height <= 0) {
                clearEntry(entry);
                continue;
            }

            const centerY = rect.top + rect.height * 0.5;
            // Only the top 25% (centerY < topZone) blurs/fades along the smoothstep curve toward the top edge;
            // the remaining 75% (including the bottom edge and cards entering from below) stays completely sharp.
            const u = Math.max(0, Math.min(1, (topZone - centerY) / topZone));
            const smooth = u * u * (3 - 2 * u);
            const weight = isMobile || entry.subtle ? 0.5 : 1;
            const strength = smooth * weight;

            const blurPx = strength * MAX_BLUR_PX;
            const opacity = 1 - strength * MAX_FADE;

            const nextFilter = blurPx < 0.01 ? '' : `blur(${blurPx.toFixed(2)}px)`;
            const nextOpacity = blurPx < 0.01 ? '' : opacity.toFixed(3);

            if (nextFilter !== entry.lastFilter) {
                if (nextFilter) entry.el.style.setProperty('--depth-filter', nextFilter);
                else entry.el.style.removeProperty('--depth-filter');
                entry.lastFilter = nextFilter;
            }
            if (nextOpacity !== entry.lastOpacity) {
                if (nextOpacity) entry.el.style.setProperty('--depth-opacity', nextOpacity);
                else entry.el.style.removeProperty('--depth-opacity');
                entry.lastOpacity = nextOpacity;
            }
        }
    }

    function scheduleUpdate() {
        if (!enabled || raf) return;
        raf = requestAnimationFrame(() => {
            raf = 0;
            applyDepth();
        });
    }

    function applyMode(next: DepthMode, options: { persist?: boolean; animate?: boolean } = {}) {
        const { persist = false, animate = false } = options;
        enabled = next === 'on';
        root.dataset.depth = next;
        if (persist) {
            try {
                localStorage.setItem(STORAGE_KEY, next);
            } catch {}
        }
        syncDepthButton();

        if (animate) {
            clearTimeout(toggleTimer);
            root.setAttribute('data-depth-toggling', '');
            toggleTimer = window.setTimeout(() => root.removeAttribute('data-depth-toggling'), 240);
        }

        if (enabled) {
            syncSelection();
            applyDepth();
        } else {
            cancelAnimationFrame(raf);
            raf = 0;
            clearAll();
        }
    }

    button?.addEventListener('click', () => {
        applyMode(enabled ? 'off' : 'on', { persist: true, animate: true });
    }, { signal });

    window.addEventListener('scroll', () => {
        if (!enabled) return;
        if (engagedEl) setEngaged(null);
        scheduleUpdate();
    }, { passive: true, signal });

    window.addEventListener('resize', scheduleUpdate, { passive: true, signal });
    window.addEventListener('orientationchange', scheduleUpdate, { passive: true, signal });
    window.addEventListener('pageshow', () => {
        const next = resolveDepth(root.dataset.depth);
        applyMode(next, { persist: false, animate: false });
    }, { signal });

    document.addEventListener('selectionchange', syncSelection, { signal });

    document.addEventListener('pointerdown', event => {
        if (!enabled) return;
        const target = event.target instanceof Element ? event.target.closest<HTMLElement>(TARGET_SELECTOR) : null;
        setEngaged(target && targetSet.has(target) ? target : null);
    }, { passive: true, signal });

    document.addEventListener('pointerup', event => {
        if (event.pointerType === 'mouse') setEngaged(null);
    }, { passive: true, signal });

    document.addEventListener('pointercancel', () => setEngaged(null), { passive: true, signal });

    reducedMotion.addEventListener('change', () => {
        if (readSavedDepth() !== null) return;
        applyMode(reducedMotion.matches ? 'off' : 'on', { persist: false, animate: false });
    }, { signal });

    window.addEventListener('storage', event => {
        if (event.key !== STORAGE_KEY) return;
        applyMode(resolveDepth(), { persist: false, animate: false });
    }, { signal });

    const streams = document.querySelector<HTMLElement>('.journal-streams');
    let resizeObserver: ResizeObserver | null = null;
    if (streams && typeof ResizeObserver !== 'undefined') {
        resizeObserver = new ResizeObserver(() => scheduleUpdate());
        resizeObserver.observe(streams);
    }

    // Apply initial depth synchronously without triggering hover/toggle transitions on first paint.
    root.removeAttribute('data-depth-ready');
    applyMode(enabled ? 'on' : 'off', { persist: false, animate: false });
    readyRaf = requestAnimationFrame(() => {
        readyRaf = 0;
        root.setAttribute('data-depth-ready', '');
    });

    const cleanup = () => {
        if (activeCleanup === cleanup) activeCleanup = null;
        ac.abort();
        cancelAnimationFrame(raf);
        cancelAnimationFrame(readyRaf);
        clearTimeout(toggleTimer);
        resizeObserver?.disconnect();
        root.removeAttribute('data-depth-ready');
        root.removeAttribute('data-depth-toggling');
    };

    activeCleanup = cleanup;
    document.addEventListener('astro:before-swap', cleanup, { once: true, signal });
}
