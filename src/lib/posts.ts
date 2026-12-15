import { getCollection, render, type CollectionEntry } from 'astro:content';

export type PostEntry = CollectionEntry<'posts'>;

const agentPromptFiles = import.meta.glob('../content/posts/*/agent-prompt.md', {
    query: '?raw',
    import: 'default',
    eager: true,
}) as Record<string, string>;

export function getPostAgentPrompt(slug: string): string | null {
    const key = `../content/posts/${slug}/agent-prompt.md`;
    const raw = agentPromptFiles[key];
    return typeof raw === 'string' && raw.trim().length > 0 ? raw.trim() : null;
}

export interface EnrichedPost {
    entry: PostEntry;
    id: string;
    data: PostEntry['data'];
    readingMinutes: number;
}

export interface TagSummary {
    name: string;
    slug: string;
    count: number;
    posts: EnrichedPost[];
}

export function formatDate(date: Date): string {
    return date.toISOString().slice(0, 10);
}

export function tagSlug(tag: string): string {
    return tag
        .trim()
        .toLowerCase()
        .replace(/\s+/g, '-')
        .replace(/[/\\?#%]+/g, '-');
}

export function estimateReadingMinutes(body = ''): number {
    const plain = body
        .replace(/```[\s\S]*?```/g, ' ')
        .replace(/`[^`]*`/g, ' ')
        .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
        .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1');
    const cjkChars = (plain.match(/[\u4e00-\u9fff]/g) ?? []).length;
    const latinWords = (plain.replace(/[\u4e00-\u9fff]/g, ' ').match(/[A-Za-z0-9_-]+/g) ?? []).length;
    const minutes = Math.ceil(cjkChars / 320 + latinWords / 200);
    return Math.max(1, minutes);
}

export interface SearchSection { slug: string; title: string }

// h2 sections for search, with the same anchors the post page renders. Numbering is dropped
// so typing "1" doesn't match every post.
export async function getSearchSections(entry: PostEntry): Promise<SearchSection[]> {
    const { headings } = await render(entry);
    return headings
        .filter(h => h.depth === 2)
        .map(h => ({ slug: h.slug, title: h.text.replace(/^\d+(\.\d+)*\.?\s*/, '') }));
}

export async function getSortedPosts(): Promise<EnrichedPost[]> {
    const entries = await getCollection('posts');
    return entries
        .sort((a, b) => b.data.published.getTime() - a.data.published.getTime())
        .map((entry) => ({
            entry,
            id: entry.id,
            data: entry.data,
            readingMinutes: estimateReadingMinutes(entry.body),
        }));
}

export function getAllTags(posts: EnrichedPost[]): TagSummary[] {
    const map = new Map<string, TagSummary>();
    for (const post of posts) {
        for (const rawTag of post.data.tags) {
            const name = rawTag.trim();
            if (!name) continue;
            const slug = tagSlug(name);
            const existing = map.get(slug);
            if (existing) {
                existing.count += 1;
                existing.posts.push(post);
            } else {
                map.set(slug, { name, slug, count: 1, posts: [post] });
            }
        }
    }
    return Array.from(map.values()).sort(
        (a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh-CN'),
    );
}
