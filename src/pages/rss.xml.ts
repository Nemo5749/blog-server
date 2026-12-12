import rss from '@astrojs/rss';
import { getCollection } from 'astro:content';
import type { APIContext } from 'astro';
import { siteProfile } from '../lib/site';

export async function GET({ site }: APIContext) {
    const posts = (await getCollection('posts')).sort(
        (a, b) => b.data.published.getTime() - a.data.published.getTime(),
    );
    return rss({
        title: siteProfile.siteName,
        description: siteProfile.tagline,
        site: site!,
        items: posts.map(({ id, data }) => ({
            title: data.title,
            description: data.description,
            pubDate: data.published,
            link: `/posts/${id}/`,
        })),
    });
}
