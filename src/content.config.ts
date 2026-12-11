import { glob } from 'astro/loaders';
import { defineCollection } from 'astro:content';
import { z } from 'astro/zod';

const posts = defineCollection({
    loader: glob({
        base: './src/content/posts',
        pattern: '*/index.md',
        generateId: ({ entry }) => entry.split('/')[0],
    }),
    schema: z.object({
        title: z.string().min(1),
        description: z.string().min(1),
        published: z.coerce.date(),
    }),
});

export const collections = { posts };
