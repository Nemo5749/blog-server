// Mounted once inside the persistent radio. The music transport never owns this gain.
export function setupAmbient() {
    const trigger = document.querySelector<HTMLButtonElement>('#ambient-open')!;
    const panel = document.querySelector<HTMLElement>('#ambient')!;
    const status = panel.querySelector<HTMLElement>('[role=status]')!;
    const tiles = [...panel.querySelectorAll<HTMLButtonElement>('[data-source]')];
    const error = panel.querySelector<HTMLElement>('.ambient-error')!;
    const slider = panel.querySelector('input')!;
    const mute = panel.querySelector<HTMLButtonElement>('.ambient-level button')!;
    const action = panel.querySelector<HTMLButtonElement>('.ambient-foot button')!;
    const compact = matchMedia('(max-width: 860px)');
    let state: 'off' | 'loading' | 'on' | 'error' = 'off';
    let selected: HTMLButtonElement | undefined;
    // Every source opens quietly at 10%; the user raises it from there.
    let volume = 10;
    let muted = false;
    let context: AudioContext | undefined;
    let current: { source: AudioBufferSourceNode; gain: GainNode } | undefined;
    let pending: AbortController | undefined;

    function render() {
        const name = selected?.getAttribute('aria-label') ?? '';
        const on = state === 'on';
        const off = state === 'off';
        const level = on && !muted ? volume : 0;
        const message = off ? '已关闭' : state === 'loading' ? '加载中' :
            state === 'error' ? '加载失败' : name + (muted ? ' · 已静音' : ' · 播放中');
        panel.dataset.state = trigger.dataset.state = on && muted ? 'muted' : state;
        if (status.textContent !== message) status.textContent = message;
        trigger.setAttribute('aria-label', '环境音，' + message);
        const dock = document.getElementById('quiet-dock');
        if (dock) {
            dock.dataset.ambient = panel.dataset.state;
            dock.querySelector('.quiet-sound')!.setAttribute('aria-label', '环境音，' + message);
            dock.querySelector('.quiet-source')!.textContent = name + ' · ' + level + '%';
        }
        trigger.querySelector('b')!.textContent = on ? muted ? '已静音' : name : '环境音';
        for (const tile of tiles) {
            const failed = tile === selected && state === 'error';
            tile.setAttribute('aria-pressed', String(tile === selected && on));
            tile.classList.toggle('failed', failed);
            tile.querySelector('small')!.textContent = failed ? '失败' : '已选';
        }
        error.querySelector('span')!.textContent = name + '音频加载失败';
        error.hidden = state !== 'error';
        mute.disabled = slider.disabled = !on;
        mute.setAttribute('aria-pressed', String(on && muted));
        slider.value = String(level);
        slider.setAttribute('aria-valuetext', level + '%');
        panel.style.setProperty('--fraction', String(level / 100));
        panel.querySelector('.ambient-level > span')!.textContent = level + '%';
        action.hidden = !selected;
        action.textContent = off ? '恢复' + name : '关闭环境音';
        panel.querySelector('.ambient-foot span')!.textContent = off
            ? name ? '上次：' + name : '点选声源即启用 · 独立于音乐'
            : on && compact.matches ? '收起继续播放 · 独立于音乐' : '独立音量 · 不影响音乐';
    }

    let fading = 0;
    function suspendIfIdle() {
        if (!fading && (state === 'off' || state === 'error')) void context?.suspend();
    }

    function stop() {
        pending?.abort();
        if (!current) return;
        const { source, gain } = current;
        const now = source.context.currentTime;
        gain.gain.setTargetAtTime(0, now, .065);
        fading++;
        source.stop(now + .4);
        current = undefined;
    }

    function turnOff() {
        stop();
        state = 'off';
        suspendIfIdle();
        render();
    }

    async function play(tile: HTMLButtonElement) {
        if (tile === selected && state === 'on') {
            if (muted) setLevel(volume);
            return;
        }
        stop();
        selected = tile;
        state = 'loading';
        muted = false;
        render();
        const request = pending = new AbortController();
        try {
            // Resume directly in the user gesture, before fetching the first loop.
            const ctx = context ??= new AudioContext();
            await ctx.resume();
            const response = await fetch(tile.dataset.src || '/ambient/' + tile.dataset.source + '.mp3', { signal: request.signal });
            if (!response.ok) throw new Error(String(response.status));
            const buffer = await ctx.decodeAudioData(await response.arrayBuffer());
            if (request.signal.aborted) return;
            const source = ctx.createBufferSource();
            source.loop = true;
            source.buffer = buffer;
            const gain = ctx.createGain();
            gain.gain.value = 0;
            source.connect(gain).connect(ctx.destination);
            source.onended = () => {
                source.disconnect();
                gain.disconnect();
                fading--;
                suspendIfIdle();
            };
            source.start();
            current = { source, gain };
            state = 'on';
            setLevel(volume, .14);
        } catch {
            if (request.signal.aborted) return;
            state = 'error';
            suspendIfIdle();
            render();
        }
    }

    function setLevel(level: number, ramp = .025) {
        if (!current) return;
        muted = level === 0;
        if (!muted) volume = level;
        current.gain.gain.setTargetAtTime(level / 100, current.gain.context.currentTime, ramp);
        render();
    }

    tiles.forEach(tile => tile.onclick = () => play(tile));
    mute.onclick = () => setLevel(muted ? volume : 0);
    slider.oninput = () => setLevel(slider.valueAsNumber);
    action.onclick = () => {
        if (state === 'off' && selected) void play(selected);
        else turnOff();
    };
    error.querySelector('button')!.onclick = () => {
        selected?.focus();
        if (selected) void play(selected);
    };

    const isOpen = () => panel.matches(':popover-open');
    function position() {
        if (!isOpen() || compact.matches || document.body.dataset.quiet) return;
        const anchor = trigger.getBoundingClientRect();
        const w = panel.offsetWidth, h = panel.offsetHeight;
        const above = anchor.bottom + h + 16 > innerHeight;
        const top = above ? anchor.top - h - 4 : anchor.bottom + 2;
        panel.style.setProperty('--panel-y', Math.max(8, Math.min(innerHeight - h - 8, top)) + 'px');
        panel.style.setProperty('--panel-x', Math.max(8, Math.min(innerWidth - w - 8, anchor.right - w)) + 'px');
    }
    const resize = new ResizeObserver(position);
    panel.addEventListener('toggle', () => {
        const opener = document.body.dataset.quiet
            ? document.querySelector<HTMLButtonElement>('.quiet-sound')! : trigger;
        opener.setAttribute('aria-expanded', String(isOpen()));
        if (isOpen()) {
            render();
            position();
            resize.observe(panel);
            window.addEventListener('resize', position);
            window.addEventListener('scroll', position, { passive: true });
            (selected || tiles[0]).focus({ preventScroll: true });
        } else {
            resize.disconnect();
            window.removeEventListener('resize', position);
            window.removeEventListener('scroll', position);
            if (panel.contains(document.activeElement) || document.activeElement === document.body) {
                opener.focus({ preventScroll: true });
            }
        }
    });
    panel.onkeydown = e => {
        if (e.key !== 'Tab') return;
        const items = [...panel.querySelectorAll<HTMLElement>('button:enabled, input:enabled')]
            .filter(el => el.getClientRects().length);
        const first = items[0], last = items[items.length - 1];
        if (document.activeElement === (e.shiftKey ? first : last)) {
            e.preventDefault();
            (e.shiftKey ? last : first).focus();
        }
    };
    let touchY = 0;
    const head = panel.querySelector<HTMLElement>('.ambient-head')!;
    head.onpointerdown = e => {
        touchY = e.clientY;
        if (e.target === head) head.setPointerCapture(e.pointerId);
    };
    head.onpointerup = e => {
        if (compact.matches && e.clientY - touchY > 48) panel.hidePopover();
    };
    compact.addEventListener('change', render);
    document.addEventListener('astro:before-swap', () => { if (isOpen()) panel.hidePopover(); });
    document.addEventListener('astro:page-load', () => {
        if (document.body.classList.contains('hills')) turnOff();
        else if (document.body.classList.contains('lake-home')) render();
    });
    render();
}
