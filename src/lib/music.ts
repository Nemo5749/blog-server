import { clock, playlists, type Edition } from '../data/music';

function pageEdition(): Edition {
    return document.body.classList.contains('hills') ? 'hills' : 'lake';
}

export function setupMusic(root: HTMLElement) {
    // Kept outside the DOM so moving the persistent controls never reloads media.
    const audio = new Audio();
    audio.preload = 'none';
    const drawer = root.querySelector<HTMLElement>('#songs')!;
    const playlist = drawer.querySelector<HTMLElement>('.playlist')!;
    const lyrics = drawer.querySelector<HTMLElement>('.lyrics')!;
    const line = root.querySelector<HTMLElement>('.line')!;
    const sliders = [...root.querySelectorAll<HTMLInputElement>('.seek input')];
    const bars = [...root.querySelectorAll<HTMLElement>('.meter i')];
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const positions = new Map<Edition, { track: number; time: number }>();
    let edition = pageEdition();
    let songs = playlists[edition].tracks;
    let quote = '';
    let current = 0, active = -1, animation = 0;
    let meterVisible = false;
    let context: AudioContext | undefined;
    let analyser: AnalyserNode | undefined;
    const bins = new Uint8Array(512);

    function spectrum() {
        cancelAnimationFrame(animation);
        if (audio.paused || !analyser || reduced.matches || document.hidden || !meterVisible) return;
        analyser.getByteFrequencyData(bins);
        bars.forEach((bar, i) => {
            const value = Math.max(...bins.subarray(3 + i * 2, 7 + i * 2));
            bar.style.transform = 'scaleY(' + (.14 + .86 * value / 255) + ')';
        });
        animation = requestAnimationFrame(spectrum);
    }

    function update() {
        const t = audio.currentTime;
        const song = songs[current];
        const duration = Number.isFinite(audio.duration) ? audio.duration : song.duration;
        for (const slider of sliders) {
            slider.max = String(duration);
            slider.value = String(t);
            slider.style.setProperty('--played', (100 * t / duration) + '%');
            slider.previousElementSibling!.textContent = clock(t);
            slider.nextElementSibling!.textContent = clock(duration);
        }
        const progress = document.querySelector<HTMLProgressElement>('.song-tail progress');
        if (progress) progress.value = t / duration;
        const dock = document.getElementById('quiet-dock');
        dock?.querySelector('.quiet-progress')?.setAttribute('stroke-dashoffset', String(1 - t / duration));
        const next = Math.max(0, song.lines.findLastIndex(([at]) => t >= at));
        if (next === active) return;
        lyrics.children[active]?.removeAttribute('aria-current');
        active = next;
        const row = lyrics.children[next] as HTMLElement;
        row.setAttribute('aria-current', 'true');
        const [, original, translation] = song.lines[next];
        line.textContent = audio.paused ? quote : translation || original;
        if (dock) {
            const track = dock.querySelector<HTMLElement>('.quiet-track')!;
            const text = audio.paused ? song.title : translation || original;
            dock.classList.toggle('playing', !audio.paused);
            dock.querySelector('[data-toggle-song]')!.setAttribute('aria-label', (audio.paused ? '播放' : '暂停') + song.title);
            if (track.textContent !== text) {
                track.textContent = text;
                if (document.body.dataset.quiet && !audio.paused && !reduced.matches) {
                    track.animate([{ opacity: 0, transform: 'translateY(6px)' }, { opacity: 1, transform: 'none' }], 300);
                }
            }
        }
        const tail = document.querySelector<HTMLElement>('.song-tail');
        if (tail) {
            tail.classList.toggle('playing', !audio.paused);
            tail.querySelector('[data-toggle-song]')!.setAttribute('aria-label', audio.paused ? '播放' : '暂停播放');
            tail.querySelector('.tail-title')!.textContent = song.title;
            tail.querySelectorAll('.stanza > *').forEach((node, i) => {
                node.textContent = song.lines[next + i - 1]?.[1] || '';
            });
            if (!audio.paused && !reduced.matches) tail.querySelector('.stanza')!.animate(
                [{transform: 'translateY(15px)', opacity: .6}, {transform: 'none', opacity: 1}], 360);
        }
        if (!audio.paused && !reduced.matches) {
            line.animate([{transform: 'translateY(70%)', opacity: 0}, {transform: 'none', opacity: 1}], 350);
        }
        if (drawer.matches(':popover-open')) {
            lyrics.scrollTo({top: row.offsetTop - (lyrics.clientHeight - row.offsetHeight) / 2,
                behavior: reduced.matches ? 'instant' : 'smooth'});
        }
    }

    function updateCards() {
        document.querySelectorAll<HTMLButtonElement>('[data-track]').forEach((card, index) => {
            const active = !audio.paused && current === index;
            card.setAttribute('aria-pressed', String(active));
            card.setAttribute('aria-label', (active ? '暂停' : '播放') + songs[index].title);
        });
    }
    document.addEventListener('click', e => {
        if ((e.target as Element).closest('[data-toggle-song]')) {
            if (audio.paused) play();
            else audio.pause();
            return;
        }
        const card = (e.target as Element).closest<HTMLButtonElement>('[data-track]');
        if (!card) return;
        const n = Number(card.dataset.track);
        if (current !== n) select(n);
        else if (audio.paused) play();
        else audio.pause();
    });
    document.addEventListener('astro:page-load', () => {
        const next = pageEdition();
        if (next !== edition) {
            positions.set(edition, { track: current, time: audio.currentTime });
            audio.pause();
            edition = next;
            loadPlaylist();
        }
        sync();
    });
    function sync() {
        updateCards();
        const motto = document.querySelector('.motto');
        if (motto) motto.textContent = quote;
        root.classList.toggle('playing', !audio.paused);
        root.querySelectorAll('[data-action="play"]').forEach(button =>
            button.setAttribute('aria-label', audio.paused ? '播放' : '暂停播放'));
        active = -1;
        lyrics.querySelector('[aria-current]')?.removeAttribute('aria-current');
        update();
        spectrum();
    }

    function play() {
        if (!context && window.AudioContext) {
            context = new AudioContext();
            analyser = context.createAnalyser();
            analyser.fftSize = 1024;
            context.createMediaElementSource(audio).connect(analyser).connect(context.destination);
        }
        if (context?.state === 'suspended') void context.resume();
        audio.play().catch(error => {
            if (error.name !== 'AbortError') {
                sync();
                line.textContent = '暂时无法播放，请换一首。';
            }
        });
    }

    function select(index: number, start = true, time = 0) {
        current = (index + songs.length) % songs.length;
        const song = songs[current];
        root.dataset.song = String(current);
        audio.src = song.url;
        if (time > 0) audio.currentTime = time;
        if (song.cover) root.style.setProperty('--record-cover', 'url("' + song.cover + '")');
        else root.style.removeProperty('--record-cover');
        const credit = drawer.querySelector<HTMLElement>('.song-credit')!;
        credit.textContent = [song.originalTitle, song.artist].filter(Boolean).join(' · ');
        credit.hidden = !credit.textContent;
        root.querySelectorAll('.song-title').forEach(title => title.textContent = song.title);
        [...playlist.children].forEach((b, i) => b.setAttribute('aria-current', String(i === current)));
        lyrics.replaceChildren(...song.lines.map(([time, text, translation]) => {
            const button = document.createElement('button');
            button.textContent = text;
            if (translation) {
                const sub = document.createElement('small');
                sub.textContent = translation;
                button.append(sub);
            }
            button.onclick = () => { audio.currentTime = time; play(); };
            return button;
        }));
        sync();
        if (start) play();
    }

    // Shuffled lists play every track once per round in a random order, then reshuffle so the
    // same track never plays twice in a row across rounds (unless the list has only one).
    let order: number[] = [];
    const shuffled = () => (playlists[edition] as { shuffle?: boolean }).shuffle === true;
    function reshuffle(after = -1) {
        order = songs.map((_, i) => i);
        for (let i = order.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [order[i], order[j]] = [order[j], order[i]];
        }
        if (order.length > 1 && order[0] === after) order.push(order.shift()!);
    }
    function step(delta: number) {
        if (!shuffled() || songs.length < 2) return current + delta;
        let at = order.indexOf(current);
        if (at < 0) { reshuffle(current); at = -1; }
        at += delta;
        if (at >= order.length) { reshuffle(current); at = 0; }
        if (at < 0) at = order.length - 1;
        return order[at];
    }

    function loadPlaylist() {
        const { name, tracks, quotes } = playlists[edition];
        songs = tracks;
        reshuffle();
        quote = quotes[Math.floor(Math.random() * quotes.length)];
        root.dataset.playlist = edition;
        root.setAttribute('aria-label', name);
        drawer.querySelector('h2')!.textContent = name;
        root.querySelectorAll<HTMLButtonElement>('[data-action="previous"], [data-action="next"]')
            .forEach(button => button.hidden = songs.length === 1);
        playlist.replaceChildren(...songs.map((song, i) => {
            const button = document.createElement('button');
            button.textContent = String(i + 1).padStart(2, '0') + '　' + song.title;
            const length = document.createElement('span');
            length.textContent = clock(song.duration);
            button.append(length);
            button.onclick = () => select(i);
            return button;
        }));
        const saved = positions.get(edition);
        select(saved?.track ?? (shuffled() ? order[0] : 0), false, saved?.time ?? 0);
    }

    root.addEventListener('click', event => {
        switch ((event.target as Element).closest('button')?.dataset.action) {
            case 'play': audio.paused ? play() : audio.pause(); break;
            case 'previous': select(step(-1)); break;
            case 'next': select(step(1)); break;
        }
    });
    sliders.forEach(slider => slider.oninput = () => { audio.currentTime = +slider.value; update(); });
    audio.onplay = audio.onpause = sync;
    audio.ontimeupdate = audio.onloadedmetadata = update;
    // A one-track list loops the same track; longer lists move on (in shuffled order if enabled).
    audio.onended = () => select(songs.length === 1 ? current : step(1));
    drawer.addEventListener('toggle', sync);
    document.addEventListener('visibilitychange', spectrum);
    new IntersectionObserver(([entry]) => {
        meterVisible = entry.isIntersecting;
        spectrum();
    }).observe(line);
    document.addEventListener('astro:before-swap', () => {
        if (drawer.matches(':popover-open')) drawer.hidePopover();
    });
    reduced.addEventListener('change', spectrum);
    loadPlaylist();
}
