import { getCollection, type CollectionEntry } from 'astro:content';

export type SkillEntry = CollectionEntry<'skills'>;

export interface SkillMeta {
    title?: string;
    domain?: string;
    summary?: string;
    dependencies?: string[];
    triggers?: string[];
    demoImage?: string;
    demoCaption?: string;
    zipPath?: string;
    updated?: string;
}

export interface SkillFile {
    path: string;
    name: string;
    language: string;
    content: string;
    lines: number;
}

export interface EnrichedSkill {
    entry: SkillEntry;
    id: string;
    name: string;
    title: string;
    domain: string;
    description: string;
    summary: string;
    dependencies: string[];
    triggers: string[];
    demoImage?: string;
    demoCaption?: string;
    zipPath?: string;
    updated?: string;
    rawSkillMd: string;
    files: SkillFile[];
}

const metaFiles = import.meta.glob('../content/skills/*/meta.json', {
    eager: true,
    import: 'default',
}) as Record<string, SkillMeta>;

const rawSkillMdFiles = import.meta.glob('../content/skills/*/SKILL.md', {
    query: '?raw',
    import: 'default',
    eager: true,
}) as Record<string, string>;

const scriptFiles = import.meta.glob('../content/skills/*/scripts/*', {
    query: '?raw',
    import: 'default',
    eager: true,
}) as Record<string, string>;

function detectLanguage(filename: string): string {
    const ext = filename.split('.').pop()?.toLowerCase() ?? '';
    if (ext === 'py') return 'python';
    if (ext === 'sh' || ext === 'bash' || ext === 'zsh') return 'sh';
    if (ext === 'ts') return 'typescript';
    if (ext === 'js' || ext === 'mjs') return 'javascript';
    if (ext === 'json') return 'json';
    if (ext === 'yaml' || ext === 'yml') return 'yaml';
    if (ext === 'md') return 'markdown';
    return ext || 'text';
}

export async function getSortedSkills(): Promise<EnrichedSkill[]> {
    const entries = await getCollection('skills');
    return entries
        .map((entry) => {
            const id = entry.id;
            const meta = metaFiles[`../content/skills/${id}/meta.json`] ?? {};
            const rawSkillMd = (rawSkillMdFiles[`../content/skills/${id}/SKILL.md`] ?? '').trim();
            const prefix = `../content/skills/${id}/`;
            const files: SkillFile[] = Object.entries(scriptFiles)
                .filter(([k]) => k.startsWith(prefix))
                .map(([k, content]) => {
                    const rel = k.slice(prefix.length);
                    const name = rel.split('/').pop() ?? rel;
                    const trimmed = content.trimEnd();
                    return {
                        path: rel,
                        name,
                        language: detectLanguage(name),
                        content: trimmed,
                        lines: trimmed ? trimmed.split(/\r?\n/).length : 0,
                    };
                })
                .sort((a, b) => a.path.localeCompare(b.path));

            return {
                entry,
                id,
                name: entry.data.name,
                title: meta.title || entry.data.name,
                domain: meta.domain || 'Agent Skill',
                description: entry.data.description,
                summary: meta.summary || entry.data.description,
                dependencies: meta.dependencies ?? [],
                triggers: meta.triggers ?? [],
                demoImage: meta.demoImage,
                demoCaption: meta.demoCaption,
                zipPath: meta.zipPath,
                updated: meta.updated,
                rawSkillMd,
                files,
            };
        })
        .sort((a, b) => (b.updated ?? '').localeCompare(a.updated ?? '') || a.id.localeCompare(b.id));
}
