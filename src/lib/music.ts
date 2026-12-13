export const songs = [
    {
        title: '麦田来信', url: '/music/wheat.mp3', duration: 36,
        lines: [
            [0, '风从山谷来'], [4.5, '轻轻翻过一页麦浪'], [9, '细细的田埂上'], [13.5, '影子比脚步还长'],
            [18, '你把夏天折进信封'], [22.5, '留一角给晚霞'], [27, '等炊烟升起的时候'], [31.5, '我就沿着香气回家'],
        ],
    },
    {
        title: '灯火归途', url: '/music/lamplight.mp3', duration: 40,
        lines: [
            [0, '晚钟落在小桥旁'], [5, '溪水把月亮带向远方'], [10, '最后一班马车走了'], [15, '石板路还留着暖意'],
            [20, '窗里亮起一盏小灯'], [25, '炉边的木柴轻轻响'], [30, '推开门，放下行囊'], [35, '小小的屋里，夜还很长'],
        ],
    },
] as const;

const quotes = ['风吹过麦田，汤正好。', '赶路之前，先坐一会儿。', '山那边，也有人在等晚饭。', '锅里咕嘟一声，天就慢了。'];
export const clock = (s: number) => Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2, '0');

export function setupMusic(root: HTMLElement) {
    // Kept outside the DOM so moving the persistent controls never reloads media.
    const audio = new Audio();
    audio.preload = 'none';
    const drawer = root.querySelector<HTMLElement>('#songs')!;
    const playlist = drawer.querySelector<HTMLElement>('.playlist')!;
    const lyrics = drawer.querySelector<HTMLElement>('.lyrics')!;
    const line = root.querySelector<HTMLElement>('.line')!;
    const sliders = [...root.querySelectorAll('input')];
    const bars = [...root.querySelectorAll('i')];
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const quote = quotes[Math.floor(Math.random() * quotes.length)];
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
        const next = Math.max(0, song.lines.findLastIndex(([at]) => t >= at));
        if (next === active) return;
        lyrics.children[active]?.removeAttribute('aria-current');
        active = next;
        const row = lyrics.children[next] as HTMLElement;
        row.setAttribute('aria-current', 'true');
        line.textContent = audio.paused ? quote : row.textContent;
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
        const card = (e.target as Element).closest<HTMLButtonElement>('[data-track]');
        if (!card) return;
        const n = Number(card.dataset.track);
        if (current !== n) select(n);
        else if (audio.paused) play();
        else audio.pause();
    });
    document.addEventListener('astro:page-load', updateCards);
    function sync() {
        updateCards();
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

    function select(index: number, start = true) {
        current = (index + songs.length) % songs.length;
        const song = songs[current];
        root.dataset.song = String(current);
        audio.src = song.url;
        root.querySelectorAll('.song-title').forEach(title => title.textContent = song.title);
        [...playlist.children].forEach((b, i) => b.setAttribute('aria-current', String(i === current)));
        lyrics.replaceChildren(...song.lines.map(([time, text]) => {
            const button = document.createElement('button');
            button.textContent = text;
            button.onclick = () => { audio.currentTime = time; play(); };
            return button;
        }));
        sync();
        if (start) play();
    }

    songs.forEach((song, i) => {
        const button = document.createElement('button');
        button.textContent = '0' + (i + 1) + '　' + song.title;
        const length = document.createElement('span');
        length.textContent = clock(song.duration);
        button.append(length);
        button.onclick = () => select(i);
        playlist.append(button);
    });
    root.addEventListener('click', event => {
        switch ((event.target as Element).closest('button')?.dataset.action) {
            case 'play': audio.paused ? play() : audio.pause(); break;
            case 'previous': select(current - 1); break;
            case 'next': select(current + 1); break;
        }
    });
    sliders.forEach(slider => slider.oninput = () => { audio.currentTime = +slider.value; update(); });
    audio.onplay = audio.onpause = sync;
    audio.ontimeupdate = audio.onloadedmetadata = update;
    audio.onended = () => select(current + 1);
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
    select(0, false);
}
