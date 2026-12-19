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
        related: z.array(z.string().min(1)).max(3).default([]),
        featured: z.boolean().default(false),
        category: z.enum(['tool', 'concept']).default('concept'),
        solves: z.string().min(1).optional(),
        prerequisites: z.array(z.string().min(1)).default([]),
        notFor: z.string().min(1).optional(),
        osAware: z.boolean().default(false),
        deepDive: z.array(z.coerce.number().int().positive()).default([]),
        agentPromptScope: z.string().min(1).optional(),
    }),
});

const skills = defineCollection({
    loader: glob({
        base: './src/content/skills',
        pattern: '*/SKILL.md',
        generateId: ({ entry }) => entry.split('/')[0],
    }),
    schema: z.object({
        name: z.string().min(1),
        description: z.string().min(1),
    }),
});

export const collections = { posts, skills };
