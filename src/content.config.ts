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
        shortTitle: z.string().min(1).optional(),
        description: z.string().min(1),
        published: z.coerce.date(),
        updated: z.coerce.date().optional(),
        author: z.string().min(1).default('小组维护者'),
        tags: z.array(z.string().min(1)).default([]),
        featured: z.boolean().default(false),
    }),
});

export const collections = { posts };
