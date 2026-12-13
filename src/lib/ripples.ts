// L4 coordinates on the 1672px design plate. These strokes never displace the picture.
const groups = [
    [-514,58,120],[-236,26,96],[197,38,70],[466,70,114],
    [-582,221,132],[-357,186,114],[-159,225,86],[-56,202,54],
    [39,239,108],[136,196,72],[238,267,103],[404,220,127],[583,196,105],
    [-236,275,111],[-92,295,67],[92,305,93],[388,295,104],[-465,301,158],
];
const bands = [
    [.03,0,.58,1,.53],[.65,0,.21,.9,.44],[.32,3,.56,.95,.27],
    [.09,7,.26,1.3,.32],[.55,11,.42,1,.37],[.39,16,.18,.95,.28],
];

export function setupRipples(canvas: HTMLCanvasElement) {
    const context = canvas.getContext('2d');
    const switches = document.querySelectorAll<HTMLButtonElement>('.water-switch');
    if (!context) {
        switches.forEach(button => button.remove());
        return;
    }
    const ctx = context;
    function brush(color: string) {
        const gradient = ctx.createLinearGradient(0, 0, 1, 0);
        gradient.addColorStop(0, color + '00');
        gradient.addColorStop(.24, color + 'd4');
        gradient.addColorStop(.65, color);
        gradient.addColorStop(1, color + '00');
        return gradient;
    }
    const light = [brush('#ffedc1'), brush('#315250')];
    const dark = [brush('#ffdcba'), brush('#1d3449')];
    const reduce = matchMedia('(prefers-reduced-motion: reduce)');
    function defaultMotion() {
        if (reduce.matches) return false;
        try { return sessionStorage.getItem('lake-motion') !== 'off'; } catch { return true; }
    }
    let enabled = defaultMotion();
    let visible = false;
    let elapsed = 0;
    let last = 0;
    let raf = 0;

    function draw(now: number) {
        raf = requestAnimationFrame(draw);
        if (last && now - last < 1000 / 24) return;
        elapsed = (elapsed + (last ? now - last : 0)) % 8000;
        last = now;
        const angle = elapsed / 8000 * 2 * Math.PI;
        const night = document.documentElement.dataset.theme === 'dark';
        const colors = night ? dark : light;
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        groups.forEach(([x, y, length], i) => {
            const phase = angle + i * 2.399;
            const left = canvas.width / 2 + x - length / 2 + Math.sin(phase) * 5;
            const top = y + Math.sin(phase + .95) * 1.45;
            const fade = (.57 + .39 * Math.cos(phase)) * (night ? .83 : 1);
            bands.forEach(([u, v, width, height, alpha], j) => {
                const d = Math.sin(phase + j * 1.37);
                ctx.setTransform(length * width * (1 + .17 * d), 0, 0, height,
                    left + u * length + 3 * d, top + v + .72 * d);
                ctx.globalAlpha = alpha * fade * (.84 + .16 * d);
                ctx.fillStyle = colors[j === 2 || j === 5 ? 1 : 0];
                ctx.fillRect(0, 0, 1, 1);
            });
        });
        ctx.resetTransform();
    }

    function sync() {
        cancelAnimationFrame(raf);
        last = 0;
        canvas.style.visibility = enabled ? 'visible' : 'hidden';
        for (const button of switches) {
            button.setAttribute('aria-pressed', String(enabled));
            button.title = enabled ? '暂停湖面动态' : '开启湖面动态';
        }
        if (enabled && visible && !document.hidden) raf = requestAnimationFrame(draw);
    }

    switches.forEach(button => button.onclick = () => {
        enabled = !enabled;
        try { sessionStorage.setItem('lake-motion', enabled ? 'on' : 'off'); } catch {}
        sync();
    });
    const observer = new IntersectionObserver(([entry]) => {
        visible = entry.isIntersecting;
        sync();
    });
    observer.observe(canvas);
    const preference = () => {
        enabled = defaultMotion();
        sync();
    };
    reduce.addEventListener('change', preference);
    document.addEventListener('visibilitychange', sync);
    document.addEventListener('astro:before-swap', () => {
        observer.disconnect();
        cancelAnimationFrame(raf);
        document.removeEventListener('visibilitychange', sync);
        reduce.removeEventListener('change', preference);
    }, {once: true});
    sync();
}
