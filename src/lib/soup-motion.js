import gsap from 'gsap/gsap-core';
import { createSoupMotion } from '../../assets/design/soup-pot/motion.js';
import track from '../../assets/design/soup-pot/playback.json';

export function startMotion(svg, onFrame) {
    const player = createSoupMotion(svg, track, gsap);
    player.setLoop(true);
    try {
        const frame = Number(sessionStorage.getItem('soup-frame'));
        if (Number.isInteger(frame)) player.seek(frame);
    } catch {}
    player.onFrame = onFrame;
    return player;
}
