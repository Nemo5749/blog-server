import { getImage } from 'astro:assets';
import type { ImageMetadata } from 'astro';

// Article backdrops live in assets/design/post-backdrops/<scene>/{day,night}.<ext>.
// A scene is used only when it has both tones, so every backdrop works in either theme.
const files = import.meta.glob<{ default: ImageMetadata }>(
    '../../assets/design/post-backdrops/*/{day,night}.{webp,jpg,jpeg,png,avif}',
    { eager: true },
);

export interface Backdrop { name: string; day: string; night: string }

export async function getPostBackdrops(): Promise<Backdrop[]> {
    const scenes = new Map<string, Partial<Record<'day' | 'night', ImageMetadata>>>();
    for (const [path, mod] of Object.entries(files)) {
        const match = path.match(/post-backdrops\/([^/]+)\/(day|night)\.\w+$/);
        if (!match) continue;
        const [, name, tone] = match;
        scenes.set(name, { ...scenes.get(name), [tone]: mod.default });
    }
    const complete = [...scenes].filter(([, s]) => s.day && s.night).sort(([a], [b]) => a.localeCompare(b));
    // Serve each tone as an optimized WebP at most 1920px wide.
    const sized = (src: ImageMetadata) => getImage({ src, format: 'webp', width: Math.min(src.width, 1920) });
    return Promise.all(complete.map(async ([name, s]) => {
        const [day, night] = await Promise.all([sized(s.day!), sized(s.night!)]);
        return { name, day: day.src, night: night.src };
    }));
}
