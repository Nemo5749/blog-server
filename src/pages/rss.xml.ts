import rss from '@astrojs/rss';
import { getCollection } from 'astro:content';
import type { APIContext } from 'astro';

export async function GET({ site }: APIContext) {
    const posts = (await getCollection('posts')).sort(
        (a, b) => b.data.published.getTime() - a.data.published.getTime(),
    );
    return rss({
        title: '小组手记',
        description: '小组成员的写作、开发与协作记录。',
        site: site!,
        items: posts.map(({ id, data }) => ({
            title: data.title,
            description: data.description,
            pubDate: data.published,
            link: `/posts/${id}/`,
        })),
    });
}
