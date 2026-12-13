import { github } from './site';

// Read only the public calendar during static generation. No client requests or tokens.
const day = 86400000;
const date = (millis: number) => new Date(millis).toISOString().slice(0, 10);
const calendar = (end: string) => Array.from({ length: 84 }, (_, i) =>
    date(Date.parse(end) - (83 - i) * day));

async function load() {
    const dates = calendar(date(Date.now()));
    const user = new URL(github).pathname;
    try {
        const response = await fetch(`https://github.com/users${user}/contributions?from=${dates[0]}&to=${dates.at(-1)}`, {
            headers: { 'Accept-Language': 'en' }, signal: AbortSignal.timeout(4500),
        });
        if (!response.ok) throw Error(String(response.status));
        const html = await response.text();
        const counts = new Map<string, number>();
        for (const [, id, n] of html.matchAll(/<tool-tip [^>]*for="(contribution-day-[^"]+)"[^>]*>\s*(No|[\d,]+) contributions?/g)) {
            counts.set(id, n === 'No' ? 0 : Number(n.replaceAll(',', '')));
        }
        const days = new Map<string, number>();
        for (const [cell] of html.matchAll(/<td [^>]*data-date="[^"]+"[^>]*>/g)) {
            const n = counts.get(cell.match(/\bid="([^"]+)"/)?.[1] || '');
            if (n !== undefined) days.set(cell.match(/data-date="([^"]+)"/)![1], n);
        }
        if (!dates.every(d => days.has(d))) throw Error('incomplete calendar');
        return { dates, days, snapshot: false };
    } catch (error) {
        // Last verified public calendar from the approved L2 design.
        console.warn('Using dated GitHub activity snapshot:', error);
        return { dates: calendar('2026-12-13'), days: new Map([['2026-11-03', 3], ['2026-12-11', 1]]), snapshot: true };
    }
}

export const activity = load();
