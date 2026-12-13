// The SVG and the measurements share a 270 × 420 coordinate system.
// The pose timeline is sampled at source timestamps, including when seeking backwards.
export function createSoupMotion(svg, data, gsap) {
    const { keys, times, streams, accents, duration, reset, fps } = data;
    const get = id => svg.querySelector('#' + id);
    const ladle = get('ladle');
    const marks = get('stir-marks');
    const pour = get('pour-stream');
    const bowl = get('bowl-liquid');
    const mug = get('mug-liquid');
    const soup = get('ladle-liquid');
    const gleam = soup.nextElementSibling;
    const jet = get('bowl-stream');
    const cupJet = get('mug-stream');
    const spill = document.createElementNS(svg.namespaceURI, 'path');
    spill.id = 'return-stream';
    spill.setAttribute('fill', '#c38156');
    svg.insertBefore(spill, marks);

    // Keep the entire scoop below the soup plane when the handle sweeps left.
    const maskId = 'below-rim-limit';
    const clip = document.createElementNS(svg.namespaceURI, 'clipPath');
    clip.id = maskId;
    const rect = document.createElementNS(svg.namespaceURI, 'rect');
    rect.setAttribute('width', '270');
    rect.setAttribute('height', '245');
    clip.append(rect);
    svg.prepend(clip);
    const submerged = document.createElementNS(svg.namespaceURI, 'g');
    submerged.setAttribute('clip-path', 'url(#' + maskId + ')');
    svg.insertBefore(submerged, spill);
    submerged.append(ladle);

    function values([, tx, ty, tilt, hx, hy]) {
        const rad = tilt * Math.PI / 180;
        // Hidden scoop positions extend the axis. Never interpolate through (0, 0).
        return {
            tx, ty, tilt,
            hx: hx ?? tx - 25 * Math.cos(rad) + 172 * Math.sin(rad),
            hy: hy ?? ty + 25 * Math.sin(rad) + 172 * Math.cos(rad),
        };
    }
    const pose = values(keys[0]);
    const track = gsap.timeline({paused: true, defaults: {ease: 'none', lazy: false}});
    for (let i = 1; i < keys.length; i++) {
        const start = times[keys[i - 1][0]];
        const end = times[keys[i][0]];
        track.to(pose, {...values(keys[i]), duration: end - start}, start);
    }
    // Only the playback loop adds a short bridge beyond the recorded 14 s.
    track.to(pose, {...values(keys[0]), duration: reset, ease: 'sine.inOut'}, duration);
    const flow = new Map(streams.map(([i, ...sample]) => [i, sample]));
    const [right, left, drip] = accents;
    const ramp = (i, start, end) => Math.min(1, Math.max(0, (i - start) / (end - start)));
    const round = n => Math.round(n * 10000) / 10000;
    function visible(node, show) {
        node.setAttribute('display', show ? 'inline' : 'none');
    }
    function level(node, x, y, fill, opacity = 1) {
        visible(node, fill > 0 && opacity > 0);
        node.setAttribute('opacity', round(opacity));
        const w = 0.35 + 0.65 * Math.sqrt(fill);
        node.setAttribute('transform', 'translate(' + x + ' ' + y + ') scale(' +
            round(w) + ' ' + round(fill) + ') translate(' + -x + ' ' + -y + ')');
    }
    function stroke(node, x, y, bx, by, end, half) {
        // The two curves meet at the measured stream section. Below it the
        // liquid falls vertically, with a slight taper where it meets the surface.
        const h = half * 0.84;
        const mid = y + (by - y) * 0.45;
        node.setAttribute('d', [
            'M', x - half, y, 'Q', x, y - half, x + half, y,
            'C', x + half, mid, bx + h, mid, bx + h, by,
            'L', bx + h, end, 'Q', bx, end + 1.4, bx - h, end,
            'L', bx - h, by, 'C', bx - h, mid, x - half, mid, x - half, y, 'Z'
        ].map(v => typeof v === 'number' ? round(v) : v).join(' '));
    }

    function render(i, bridge = 0) {
        track.time(bridge ? duration + bridge * reset : times[i], true);
        const {tx, ty, tilt, hx, hy} = pose;
        const rad = tilt * Math.PI / 180;
        const a = Math.cos(rad), b = -Math.sin(rad);
        // Register both anchors of the approved master, (7,0) and (-18,172).
        const c = (hx - tx + 25 * a) / 172, d = (hy - ty + 25 * b) / 172;
        const e = tx - 7 * a, f = ty - 7 * b;
        ladle.setAttribute('transform', 'matrix(' + [a,b,c,d,e,f].join(' ') + ')');
        const lifted = i >= 249 && i < 350;
        if (lifted && ladle.parentNode !== svg) svg.insertBefore(ladle, pour);
        if (!lifted && ladle.parentNode !== submerged) submerged.append(ladle);

        const sweep = i < left.start ? right : left;
        const progress = ramp(i, sweep.start, sweep.endExclusive);
        visible(marks, i >= sweep.start && i < sweep.endExclusive);
        const size = 0.38 + 0.62 * Math.sin(Math.PI * Math.min(1, progress * 2) / 2);
        const mx = sweep === right ? 184 + 5 * progress : 91 - 7 * progress;
        marks.setAttribute('transform', 'translate(' + mx + ' ' + (149 - 5 * progress) +
            ') scale(' + (sweep === right ? -size : size) + ' ' + size + ') translate(-88 -148)');
        marks.setAttribute('opacity', 1 - ramp(progress, 0.74, 1));

        // Empty the ladle in two portions. The exposed soup in the vessels
        // expands under its own rim, then fades in the order seen on screen.
        const first = ramp(i, 284, 298), second = ramp(i, 315, 331);
        const remaining = (1 - first * 0.48) * (1 - second);
        level(soup, -41, 166, remaining);
        gleam.setAttribute('opacity', remaining);
        level(bowl, 156, 337, first, 1 - ramp(i, 392, 411));
        level(mug, 184, 300, second, (1 - ramp(i, 401, 419) * 0.72) * (1 - bridge));

        const x = -41 * a + 166 * c + e, y = -41 * b + 166 * d + f;
        const sample = flow.get(i);
        visible(pour, !!sample);
        visible(jet, sample?.[0] === 'bowl');
        visible(cupJet, sample?.[0] === 'mug');
        if (sample?.[0] !== 'bowl') jet.setAttribute('d', 'M0 0');
        if (sample?.[0] !== 'mug') cupJet.setAttribute('d', 'M0 0');
        if (sample) {
            const [target, bx, by, pixels] = sample;
            const toBowl = target === 'bowl';
            stroke(toBowl ? jet : cupJet, x, y, bx, by,
                toBowl ? 335 - first * 3 : 299 - second * 2, Math.max(1.3, pixels / 23));
        }
        const dripping = i >= drip.start && i < drip.endExclusive;
        visible(spill, dripping);
        if (dripping) {
            const t = ramp(i, drip.start, drip.endExclusive);
            stroke(spill, x, y, x + 1, y + (237-y) * 0.56, 238, 3.6 * (1 - t * t));
        } else {
            spill.setAttribute('d', 'M0 0');
        }
    }

    // Keep seeking, normal playback and low-frame-rate displays on one clock.
    const total = times.length;
    const last = total - 1;
    let frame = -1, loop = false;
    const clock = {seconds: 0};
    function paint(force = false) {
        const i = Math.min(last, Math.floor(clock.seconds * fps + 0.0001));
        const bridge = ramp(clock.seconds, duration, duration + reset);
        if (!force && i === frame && !bridge) return;
        frame = i;
        render(i, bridge);
        api.onFrame?.(frame, bridge);
    }
    const player = gsap.to(clock, {
        paused: true, seconds: duration + reset, duration: duration + reset,
        ease: 'none', lazy: false,
        onUpdate() {
            if (!loop && clock.seconds >= duration) {
                player.pause();
                player.time(duration, true);
                paint(true);
                api.onStop?.();
                return;
            }
            paint();
        },
    });
    const api = {
        get frame() { return frame; },
        get playing() { return !player.paused(); },
        setLoop(value) {
            const time = clock.seconds;
            loop = value;
            player.repeat(value ? -1 : 0).totalTime(value ? time : Math.min(time, duration), true);
            paint(true);
        },
        speed(value) { player.timeScale(value); },
        seek(i) {
            const n = Math.min(last, Math.max(0, Math.round(i)));
            player.pause().totalTime(n / fps, true);
            paint(true);
        },
        play() {
            if (!loop && frame === last) api.seek(0);
            player.play();
        },
        pause() { player.pause(); },
        destroy() { player.kill(); track.kill(); },
    };
    api.seek(0);
    return api;
}
