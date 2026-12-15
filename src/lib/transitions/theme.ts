// G · 暮色渐变: switching day/night on the current page.
//
// The new theme is applied at 0 ms (button label, stored preference, theme-color), so the page is
// immediately in its final state underneath. The scenery then dims or brightens through a fading
// copy of the previous backdrop, while panels, navigation and text change colour as foreground/
// background pairs over 30-270 ms. Nothing is moved, rescaled or re-entered, no full-screen black
// layer covers content, and no history entry is written.

import { claim, isDark, narrow, reducedMotion, running, settle } from './core';

const DESKTOP = 320, MOBILE = 260;

/** Copy the visible backdrop layers as they look right now, so the old theme can fade out over the new one. */
function freezeBackdrop(): HTMLElement | null {
    const lake = document.querySelector<HTMLElement>('.lake .landscape');
    const post = document.querySelector<HTMLElement>('.post-page .post-backdrop');
    const hills = document.querySelector<HTMLElement>('.hills .village');
    const source = lake ?? post ?? hills;
    if (!source) return null;
    const ghost = source.cloneNode(true) as HTMLElement;
    ghost.classList.add('g-ghost');
    ghost.setAttribute('aria-hidden', 'true');
    ghost.querySelectorAll('canvas').forEach(c => c.remove());
    // Pin the computed look of the frozen copy: the pseudo-element art, filters and both day/night
    // layers keep the old theme while the live layers switch.
    if (lake) {
        const before = getComputedStyle(lake, '::before'), after = getComputedStyle(lake, '::after');
        ghost.style.setProperty('--g-before-filter', before.filter);
        ghost.style.setProperty('--g-after-bg', after.backgroundImage);
        ghost.style.setProperty('--lake-parallax', lake.style.getPropertyValue('--lake-parallax'));
        ghost.style.setProperty('--lake-scale', lake.style.getPropertyValue('--lake-scale'));
        ghost.style.background = getComputedStyle(document.body).background;
        ghost.style.backgroundAttachment = 'fixed';
    }
    if (post) {
        const night = source.querySelector<HTMLElement>('.post-backdrop-night');
        const scrim = source.querySelector<HTMLElement>('.post-backdrop-scrim');
        const gNight = ghost.querySelector<HTMLElement>('.post-backdrop-night');
        const gScrim = ghost.querySelector<HTMLElement>('.post-backdrop-scrim');
        if (night && gNight) gNight.style.opacity = getComputedStyle(night).opacity;
        if (scrim && gScrim) gScrim.style.background = getComputedStyle(scrim).backgroundImage;
        const stage = source.querySelector<HTMLElement>('.post-backdrop-stage');
        const gStage = ghost.querySelector<HTMLElement>('.post-backdrop-stage');
        if (stage && gStage) gStage.style.setProperty('--post-parallax', stage.style.getPropertyValue('--post-parallax'));
        ghost.style.background = getComputedStyle(document.body).backgroundColor;
    }
    if (hills) ghost.style.backgroundImage = getComputedStyle(hills).backgroundImage;
    source.after(ghost);
    return ghost;
}

function applyTheme(next: 'light' | 'dark') {
    const root = document.documentElement;
    root.dataset.theme = next;
    try { localStorage.setItem('blog-theme', next); } catch {}
    // labelTheme / syncThemeColor live in BaseLayout's inline script.
    (window as unknown as { labelTheme?: () => void }).labelTheme?.();
    (window as unknown as { syncThemeColor?: () => void }).syncThemeColor?.();
}

/** Toggle the theme with the G transition. Rapid repeat clicks re-target from the visible state. */
export function toggleTheme() {
    const next = isDark() ? 'light' : 'dark';
    // A theme switch during C or D takes effect at once and ends the running transition.
    if (running('C') || running('D')) { settle(); applyTheme(next); return; }
    if (reducedMotion()) { settle(); applyTheme(next); return; }

    const duration = narrow() ? MOBILE : DESKTOP;
    // A second click while dimming: freeze what is on screen now (a mid-way blend) and fade from it.
    const previous = document.querySelector<HTMLElement>('.g-ghost');
    const previousOpacity = previous ? Number(getComputedStyle(previous).opacity) : 1;
    settle();
    const ghost = freezeBackdrop();
    if (ghost && previous) ghost.style.opacity = String(previousOpacity);

    const root = document.documentElement;
    root.style.setProperty('--g-duration', duration + 'ms');
    root.toggleAttribute('data-theme-fading', true);
    applyTheme(next);

    let timer = 0;
    const finish = () => {
        clearTimeout(timer);
        ghost?.getAnimations().forEach(a => a.cancel());
        ghost?.remove();
        root.removeAttribute('data-theme-fading');
        root.style.removeProperty('--g-duration');
    };
    const release = claim('G', finish);
    if (ghost) {
        ghost.animate([{ opacity: Number(ghost.style.opacity || 1) }, { opacity: 0 }],
            { duration, easing: 'ease-in-out', fill: 'forwards' });
    }
    timer = window.setTimeout(() => { if (release()) finish(); }, duration + 40);
}
