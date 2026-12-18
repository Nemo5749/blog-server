import { github } from './site';

// Read only the public calendar during static generation. No client requests or tokens.
const DAY_MS = 86_400_000;
const ACTIVITY_TZ = process.env.ACTIVITY_TZ || 'Asia/Shanghai';

const formatUtcDate = (millis: number) => new Date(millis).toISOString().slice(0, 10);
const formatTzDate = (millis: number, timeZone: string) =>
    new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(millis);

const calendar = (end: string) =>
    Array.from({ length: 84 }, (_, i) => formatUtcDate(Date.parse(end) - (83 - i) * DAY_MS));

/**
 * Pick the latest date guaranteed to exist on GitHub's UTC calendar:
 * At 04:00 Asia/Shanghai (20:00 UTC previous day), this resolves to yesterday (D - 1),
 * cleanly capturing the entire previous day without hitting an incomplete-calendar error.
 */
function resolveEndDate(now = Date.now()): string {
    const utcToday = formatUtcDate(now);
    const tzToday = formatTzDate(now, ACTIVITY_TZ);
    return tzToday <= utcToday ? tzToday : utcToday;
}

async function fetchContributionsHtml(url: string): Promise<string> {
    let lastError: unknown;
    for (let attempt = 1; attempt <= 2; attempt++) {
        try {
            const response = await fetch(url, {
                headers: {
                    'Accept-Language': 'en',
                    'User-Agent': 'team-blog-activity-sync/1.0',
                    'Cache-Control': 'no-cache',
                },
                signal: AbortSignal.timeout(8000),
            });
            if (!response.ok) throw Error(`HTTP ${response.status}`);
            return await response.text();
        } catch (err) {
            lastError = err;
            if (attempt < 2) await new Promise((r) => setTimeout(r, 600));
        }
    }
    throw lastError;
}

async function load() {
    const endDate = resolveEndDate();
    const dates = calendar(endDate);
    const user = new URL(github).pathname;
    const url = `https://github.com/users${user}/contributions?from=${dates[0]}&to=${dates.at(-1)}`;
    try {
        const html = await fetchContributionsHtml(url);
        const counts = new Map<string, number>();
        for (const [, id, n] of html.matchAll(/<tool-tip [^>]*for="(contribution-day-[^"]+)"[^>]*>\s*(No|[\d,]+) contributions?/g)) {
            counts.set(id, n === 'No' ? 0 : Number(n.replaceAll(',', '')));
        }
        const days = new Map<string, number>();
        for (const [cell] of html.matchAll(/<td [^>]*data-date="[^"]+"[^>]*>/g)) {
            const n = counts.get(cell.match(/\bid="([^"]+)"/)?.[1] || '');
            if (n !== undefined) days.set(cell.match(/data-date="([^"]+)"/)![1], n);
        }
        const covered = dates.filter((d) => days.has(d)).length;
        if (covered < dates.length - 1) throw Error(`incomplete calendar (${covered}/${dates.length})`);
        for (const d of dates) {
            if (!days.has(d)) days.set(d, 0);
        }
        return { dates, days, snapshot: false };
    } catch (error) {
        // Fallback snapshot if offline or GitHub is unreachable during local build.
        console.warn('Using dated GitHub activity snapshot:', error);
        return {
            dates: calendar('2026-12-17'),
            days: new Map([['2026-11-03', 3], ['2026-12-11', 1]]),
            snapshot: true,
        };
    }
}

export const activity = load();
